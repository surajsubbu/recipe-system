"""
Celery tasks: ingest_url_task (main) and transcribe_youtube_background (enhancement)

Main task (ingest_url_task):
  Full AI pipeline: classify → scrape/transcribe → extract → normalize → persist.
  For YouTube videos, now prefers description-based extraction + queues background transcription.

Background task (transcribe_youtube_background):
  Transcribes YouTube video and enhances existing recipe with additional info from transcript.

The task is designed to be resilient:
  - Progress states are emitted so the frontend can show live status.
  - Each expensive step has its own exception handling.
  - Temporary failures (network, AI API) retry up to 3 times with back-off;
    permanent ones (no recipe on the page, unsafe/unsupported URL) fail at once.
  - Importing a URL the user already has returns the existing recipe.
  - The DB session is opened once per task execution and always closed.

Returns:
    { "recipe_id": <int> }   on success
Raises:
    Exception (after retries exhausted) — Celery marks task as FAILURE.
"""
import logging
from typing import Optional

from celery import Task
from celery.exceptions import MaxRetriesExceededError
from sqlalchemy.orm import Session

from app.worker import celery_app

logger = logging.getLogger(__name__)


class PermanentIngestError(Exception):
    """A failure that retrying won't fix — shown to the user as-is."""


def _public_links(links: list[str]) -> list[str]:
    from app.utils.net import is_public_url  # noqa: PLC0415
    return [link for link in links if is_public_url(link)]


# ─── Task base class ──────────────────────────────────────────────────────────

class IngestTask(Task):
    """
    Lazy-initialise a sync DB session per worker process.
    The session is closed in after_return() to prevent connection leaks.
    """
    abstract = True
    _db: Optional[Session] = None

    @property
    def db(self) -> Session:
        if self._db is None:
            from app.database import SyncSessionLocal  # noqa: PLC0415
            self._db = SyncSessionLocal()
        return self._db

    def after_return(self, status, retval, task_id, args, kwargs, einfo):
        if self._db is not None:
            self._db.close()
            self._db = None


# ─── Task ─────────────────────────────────────────────────────────────────────

@celery_app.task(
    bind=True,
    base=IngestTask,
    name="app.tasks.ingest.ingest_url_task",
    max_retries=3,
)
def ingest_url_task(self, url: str, user_id: int, force: bool = False) -> dict:
    """
    Full recipe ingestion pipeline.

    Steps:
      1. Classify URL (web recipe vs YouTube)
      2a. Web recipe: scrape with recipe-scrapers, fall back to BeautifulSoup
      2b. YouTube: download audio with yt-dlp, transcribe with Whisper
      3. Extract structured RecipeData (fast model for structured scrapes;
                                        smart model for unstructured text)
      4. Normalize ingredient names + assign grocery categories (balanced model)
      5. Persist Recipe, Ingredients, Steps, Tags to PostgreSQL
    """
    job_id = self.request.id
    attempt = self.request.retries + 1
    logger.info("[ingest] job=%s  attempt=%d  url=%s  user_id=%d",
                job_id, attempt, url, user_id)

    from app.agents.extractor_agent import RecipeIncompleteError  # noqa: PLC0415
    from app.utils.net import UnsafeURLError  # noqa: PLC0415
    from app.utils.text import clean_source_url  # noqa: PLC0415

    url = clean_source_url(url)

    try:
        # ── Step 0: Already imported? ─────────────────────────────────────────
        existing_id = None if force else _existing_recipe_id(self.db, url, user_id)
        if existing_id:
            logger.info("[ingest] %s already imported as recipe %d", url, existing_id)
            return {"recipe_id": existing_id, "duplicate": True, "user_id": user_id}

        # ── Step 1: Classify URL ──────────────────────────────────────────────
        _progress(self, "Classifying URL…")
        from app.agents.router_agent import URLType, classify_url  # noqa: PLC0415

        url_type = classify_url(url)
        logger.info("[ingest] URL type: %s", url_type)

        if url_type == URLType.unknown:
            raise PermanentIngestError("This link isn't supported — paste a recipe page, YouTube or Instagram link.")

        # ── Step 2 + 3: Scrape / transcribe → extract ─────────────────────────
        from app.agents.extractor_agent import RecipeData  # noqa: PLC0415
        from app.agents.extractor_agent import from_structured, from_text

        if url_type == URLType.youtube:
            _progress(self, "Fetching YouTube video metadata…")
            from app.services.youtube import get_metadata_only, get_transcript  # noqa: PLC0415

            meta = get_metadata_only(url)
            title = meta.get("title") or ""
            description = meta.get("description") or ""
            thumbnail_url = meta.get("thumbnail")
            transcript = ""

            # ── Try to get transcript immediately (subtitles or Whisper) ────────
            _progress(self, "Extracting transcript from video…")
            try:
                yt_result = get_transcript(url)
                transcript = yt_result.transcript
                logger.info("[ingest] Got transcript (%d chars, source: %s)",
                           len(transcript), yt_result.transcript_source)
            except Exception as exc:
                logger.warning("[ingest] Could not extract transcript: %s", exc)
                # Continue with description only if transcript fails

            # ── Try to find and scrape a recipe blog link from the description ──
            secondary_source_url = None
            structured_from_link = None
            try:
                from app.services.youtube import extract_recipe_links  # noqa: PLC0415
                recipe_links = _public_links(extract_recipe_links(description))
                if recipe_links:
                    _progress(self, "Found recipe link in description, scraping…")
                    from app.services.scraper import scrape_url  # noqa: PLC0415
                    for link in recipe_links[:3]:  # try up to 3 links
                        try:
                            scrape = scrape_url(link)
                            if scrape.structured:
                                structured_from_link = scrape
                                secondary_source_url = link
                                logger.info("[ingest] Scraped structured recipe from: %s", link)
                                break
                        except Exception as link_exc:
                            logger.debug("[ingest] Failed to scrape %s: %s", link, link_exc)
                            continue
            except Exception as exc:
                logger.debug("[ingest] Recipe link extraction failed: %s", exc)

            # ── Step 2a: Extract recipe data ─────────────────────────────────
            _progress(self, "Extracting recipe from video…")

            if structured_from_link and structured_from_link.structured:
                # Use the structured data from the blog link (more reliable)
                recipe_data = from_structured(structured_from_link.data, source_url=url)
                if not recipe_data.steps:
                    logger.info("[ingest] Structured blog link had 0 steps — LLM fallback")
                    _progress(self, "Blog link missing steps — extracting recipe with AI…")
                    saved_title = recipe_data.title
                    saved_image = recipe_data.image_url
                    blog_raw = structured_from_link.data.get("raw_text", "")
                    fallback_text = blog_raw or (
                        f"{transcript}\n\n---\nVideo description:\n{description[:2000]}"
                        if transcript else description
                    )
                    recipe_data = from_text(text=fallback_text, source_url=url, title_hint=saved_title or title)
                    if not recipe_data.image_url:
                        recipe_data.image_url = saved_image or thumbnail_url
                # Supplement with transcript timestamps if available
                if transcript and yt_result.timestamped_transcript:
                    # Re-extract just for timestamps from transcript
                    ts_lines = [
                        f"[{int(t)}s] {text}"
                        for t, text in yt_result.timestamped_transcript
                    ]
                    ts_text = "\n".join(ts_lines)
                    try:
                        ts_recipe = from_text(text=ts_text, source_url=url, title_hint=title)
                        # Map timestamps from transcript extraction to structured steps
                        if ts_recipe.steps:
                            ts_map = {s.order: s.video_timestamp_seconds for s in ts_recipe.steps if s.video_timestamp_seconds}
                            for step in recipe_data.steps:
                                if step.order in ts_map and step.video_timestamp_seconds is None:
                                    step.video_timestamp_seconds = ts_map[step.order]
                    except Exception:
                        pass  # timestamps are nice-to-have
            else:
                if transcript and yt_result.timestamped_transcript:
                    # Build [Ns] prefixed text so the LLM can map steps to timestamps
                    ts_lines = [
                        f"[{int(t)}s] {text}"
                        for t, text in yt_result.timestamped_transcript
                    ]
                    combined_text = "\n".join(ts_lines) + f"\n\n---\nVideo description:\n{description[:2000]}"
                elif transcript:
                    combined_text = f"{transcript}\n\n---\nVideo description:\n{description[:2000]}"
                else:
                    combined_text = description

                recipe_data: RecipeData = from_text(
                    text=combined_text,
                    source_url=url,
                    title_hint=title,
                )

            # Use the YouTube thumbnail as the recipe image if none was found
            if not recipe_data.image_url and thumbnail_url:
                recipe_data.image_url = thumbnail_url

            # Store transcript only when non-empty (None → not shown in UI)
            recipe_data.transcript = transcript if transcript else None

            # Store secondary source URL if we found a recipe blog
            if secondary_source_url:
                recipe_data.secondary_source_url = secondary_source_url

        elif url_type == URLType.instagram:
            # Phase 1: fast metadata (no audio download)
            _progress(self, "Fetching Instagram post metadata…")
            from app.services.instagram import get_instagram_metadata, transcribe_instagram  # noqa: PLC0415

            meta = get_instagram_metadata(url)
            title = meta.title
            description = meta.description   # caption text
            thumbnail_url = meta.thumbnail_url
            transcript = ""

            # Phase 2: check caption for recipe links (free, no audio needed)
            secondary_source_url = None
            structured_from_link = None
            try:
                from app.services.youtube import extract_recipe_links  # noqa: PLC0415
                recipe_links = _public_links(extract_recipe_links(description))
                if recipe_links:
                    _progress(self, "Found recipe link in caption, scraping…")
                    from app.services.scraper import scrape_url  # noqa: PLC0415
                    for link in recipe_links[:3]:
                        try:
                            scrape = scrape_url(link)
                            if scrape.structured:
                                structured_from_link = scrape
                                secondary_source_url = link
                                break
                        except Exception as link_exc:
                            logger.debug("[ingest] Caption link scrape failed %s: %s", link, link_exc)
            except Exception as exc:
                logger.debug("[ingest] Caption link extraction failed: %s", exc)

            _progress(self, "Extracting recipe from Instagram post…")
            if structured_from_link and structured_from_link.structured:
                # Structured data from caption link — skip audio entirely
                recipe_data = from_structured(structured_from_link.data, source_url=url)
                if not recipe_data.steps:
                    saved_title, saved_image = recipe_data.title, recipe_data.image_url
                    blog_raw = structured_from_link.data.get("raw_text", "")
                    if blog_raw:
                        fallback_text = blog_raw
                    elif description.strip():
                        # Caption might have the recipe — try without audio first
                        fallback_text = description
                    else:
                        # Last resort: download and transcribe audio
                        _progress(self, "Transcribing Instagram audio for missing steps…")
                        transcript = transcribe_instagram(url)
                        fallback_text = f"{transcript}\n\n---\nCaption:\n{description}" if transcript else description
                    recipe_data = from_text(text=fallback_text, source_url=url, title_hint=saved_title or title)
                    if not recipe_data.image_url:
                        recipe_data.image_url = saved_image or thumbnail_url
            elif description.strip():
                # Caption has content — try to extract recipe from it without audio
                recipe_data = from_text(text=description, source_url=url, title_hint=title)
                if not recipe_data.steps:
                    # Caption wasn't enough — fall back to audio transcription
                    logger.info("[ingest] Caption-only extraction yielded no steps — transcribing audio")
                    _progress(self, "Transcribing Instagram audio…")
                    transcript = transcribe_instagram(url)
                    if transcript:
                        combined = f"{transcript}\n\n---\nCaption:\n{description}"
                        recipe_data = from_text(text=combined, source_url=url, title_hint=title)
            else:
                # No caption — must transcribe audio
                _progress(self, "Transcribing Instagram audio…")
                transcript = transcribe_instagram(url)
                if not transcript.strip():
                    raise PermanentIngestError(
                        "Could not extract any content from this Instagram post — "
                        "the caption was empty and audio transcription failed. "
                        "This usually means Instagram requires authentication. "
                        "Add an instagram.txt cookies file to /app/cookies/ to enable this."
                    )
                recipe_data = from_text(text=transcript, source_url=url, title_hint=title)

            if not recipe_data.image_url and thumbnail_url:
                recipe_data.image_url = thumbnail_url
            recipe_data.transcript = transcript or None
            if secondary_source_url:
                recipe_data.secondary_source_url = secondary_source_url

        else:  # web_recipe
            _progress(self, "Scraping recipe page…")
            from app.services.scraper import scrape_url  # noqa: PLC0415

            scrape = scrape_url(url)

            if scrape.structured:
                _progress(self, "Parsing structured recipe data…")
                recipe_data = from_structured(scrape.data, source_url=url)
                if not recipe_data.steps:
                    raw_text = scrape.data.get("raw_text", "")
                    if raw_text:
                        logger.info("[ingest] Structured scrape had 0 steps — LLM fallback")
                        _progress(self, "Structured data missing steps — extracting with AI…")
                        saved_title = recipe_data.title
                        saved_image = recipe_data.image_url
                        recipe_data = from_text(text=raw_text, source_url=url, title_hint=saved_title)
                        if not recipe_data.image_url and saved_image:
                            recipe_data.image_url = saved_image
            else:
                _progress(self, "Extracting recipe with AI…")
                recipe_data = from_text(
                    text=scrape.data.get("raw_text", ""),
                    source_url=url,
                    title_hint=scrape.data.get("title", ""),
                )

            # Apply scraped image when LLM didn't find one
            if not recipe_data.image_url and scrape.data.get("image"):
                recipe_data.image_url = scrape.data["image"]

        logger.info(
            "[ingest] Extracted: %r — %d ingredients, %d steps, %d tags",
            recipe_data.title,
            len(recipe_data.ingredients),
            len(recipe_data.steps),
            len(recipe_data.tags),
        )
        from app.agents.extractor_agent import validate_recipe  # noqa: PLC0415
        validate_recipe(recipe_data)
        recipe_data.source_url = url

        # ── Step 4: Normalize ingredients ─────────────────────────────────────
        _progress(self, "Normalizing ingredients…")
        from app.agents.normalizer_agent import normalize_ingredients  # noqa: PLC0415

        ingredient_names = [ing.name for ing in recipe_data.ingredients]
        norm_map = {
            r.original_name: r
            for r in normalize_ingredients(ingredient_names)
        }

        # ── Step 4b: Apply deterministic dietary tags ──────────────────────────
        from app.agents.extractor_agent import apply_dietary_tags  # noqa: PLC0415
        apply_dietary_tags(recipe_data, norm_map)

        # ── Step 5: Persist to database ────────────────────────────────────────
        _progress(self, "Saving recipe to database…")
        recipe_id = _save_recipe(self.db, recipe_data, norm_map, user_id)

        logger.info("[ingest] Done — recipe_id=%d", recipe_id)
        return {"recipe_id": recipe_id, "user_id": user_id}

    except (PermanentIngestError, RecipeIncompleteError, UnsafeURLError) as exc:
        logger.warning("[ingest] job=%s failed permanently: %s", job_id, exc)
        raise PermanentIngestError(str(exc)) from None

    except Exception as exc:
        logger.exception("[ingest] job=%s failed (attempt %d): %s", job_id, attempt, exc)
        try:
            # Exponential back-off: 30s, 60s, 120s
            countdown = 30 * (2 ** self.request.retries)
            raise self.retry(exc=exc, countdown=countdown)
        except MaxRetriesExceededError:
            logger.error("[ingest] job=%s — max retries exceeded", job_id)
            raise exc


# ─── Progress helper ──────────────────────────────────────────────────────────

def _progress(task: Task, message: str) -> None:
    """Update Celery task state with a human-readable progress message."""
    task.update_state(state="STARTED", meta={"progress": message})
    logger.info("[ingest] %s", message)


# ─── Database persistence ─────────────────────────────────────────────────────

def _existing_recipe_id(db: Session, url: str, user_id: int) -> Optional[int]:
    """The user's recipe already imported from this (cleaned) URL, if any."""
    from app.models import Recipe  # noqa: PLC0415
    row = (
        db.query(Recipe.id)
        .filter(Recipe.owner_id == user_id, Recipe.source_url == url)
        .order_by(Recipe.id)
        .first()
    )
    return row[0] if row else None


def _save_recipe(
    db: Session,
    recipe_data,
    norm_map: dict,
    user_id: int,
) -> int:
    """
    Write RecipeData to the database inside a single transaction.
    Returns the new recipe's integer ID.
    """
    from app.models import Ingredient, Recipe, Step, Tag  # noqa: PLC0415
    from app.services.media import save_image  # noqa: PLC0415
    from app.utils.text import canonical_unit  # noqa: PLC0415

    # Keep our own copy — Instagram/CDN image links expire within days
    image_url = save_image(recipe_data.image_url) or recipe_data.image_url

    # ── Recipe row ─────────────────────────────────────────────────────────────
    recipe = Recipe(
        title=recipe_data.title,
        description=recipe_data.description,
        source_url=recipe_data.source_url,
        secondary_source_url=getattr(recipe_data, 'secondary_source_url', None),
        image_url=image_url,
        cook_time_minutes=recipe_data.cook_time,
        prep_time_minutes=recipe_data.prep_time,
        servings=recipe_data.servings,
        cuisine=getattr(recipe_data, 'cuisine', None),
        difficulty=getattr(recipe_data, 'difficulty', None),
        calories_per_serving=getattr(recipe_data, 'calories_per_serving', None),
        transcript=recipe_data.transcript,
        owner_id=user_id,
    )
    db.add(recipe)
    db.flush()  # populate recipe.id before adding children

    # ── Ingredients ────────────────────────────────────────────────────────────
    for ing in recipe_data.ingredients:
        norm = norm_map.get(ing.name)
        db.add(Ingredient(
            recipe_id=recipe.id,
            name=ing.name[:500],
            amount=ing.amount,
            unit=canonical_unit(ing.unit),
            normalized_name=(
                norm.normalized_name if norm else ing.name.lower().strip()
            ),
            parent_name=norm.parent if norm else None,
            category=(
                norm.category if norm else "other"
            ),
            section=getattr(ing, 'section', None),
        ))

    # ── Steps ──────────────────────────────────────────────────────────────────
    for step in recipe_data.steps:
        db.add(Step(
            recipe_id=recipe.id,
            order=step.order,
            instruction=step.instruction,
            timer_seconds=step.timer_seconds,
            video_timestamp_seconds=step.video_timestamp_seconds,
            section=getattr(step, 'section', None),
        ))

    # ── Tags (get-or-create) ───────────────────────────────────────────────────
    for raw_tag in recipe_data.tags:
        tag_name = raw_tag.strip().lower()
        if not tag_name:
            continue
        tag = db.query(Tag).filter(Tag.name == tag_name).first()
        if not tag:
            tag = Tag(name=tag_name)
            db.add(tag)
            db.flush()
        recipe.tags.append(tag)

    db.commit()
    logger.info("[ingest] Recipe id=%d committed to DB", recipe.id)
    return recipe.id


# ─── Background transcription task ────────────────────────────────────────────

@celery_app.task(
    bind=True,
    base=IngestTask,
    name="app.tasks.ingest.transcribe_youtube_background",
    max_retries=2,
)
def transcribe_youtube_background(self, url: str, title_hint: str = "") -> dict:
    """
    Background task: Transcribe YouTube video and extract additional recipe info.

    This task runs asynchronously after the initial recipe has been extracted
    from the video description. It transcribes the audio and looks for additional
    details (e.g., tips, variations, alternative measurements) that can enhance
    the recipe.

    The task is designed to fail silently if transcription isn't possible —
    the recipe is already saved, so this is just enhancement.
    """
    job_id = self.request.id
    logger.info("[youtube-bg] job=%s transcribe_background for: %s", job_id, url)

    try:
        # Try to transcribe the video
        logger.info("[youtube-bg] Downloading & transcribing audio from: %s", url)
        from app.services.youtube import get_transcript  # noqa: PLC0415

        yt = get_transcript(url)

        if not yt.transcript or len(yt.transcript) < 100:
            logger.warning(
                "[youtube-bg] Transcript too short (%d chars), skipping enhancement",
                len(yt.transcript or ""),
            )
            return {"status": "skipped", "reason": "transcript too short"}

        logger.info(
            "[youtube-bg] Transcribed %d chars from: %s (source: %s)",
            len(yt.transcript),
            yt.title or title_hint,
            yt.transcript_source,
        )

        # Log success — the transcript is available if needed for manual review
        # Recipes are already created, so transcription failures don't affect the user
        return {
            "status": "completed",
            "transcript_source": yt.transcript_source,
            "transcript_length": len(yt.transcript),
        }

    except RuntimeError as exc:
        logger.warning(
            "[youtube-bg] job=%s transcription failed (expected for restricted videos): %s",
            job_id,
            exc,
        )
        # Don't retry for RuntimeError (video unavailable, age-restricted, etc.)
        # Recipe is already saved from description, so this is just a nice-to-have
        return {
            "status": "failed",
            "reason": "transcription unavailable",
            "detail": str(exc),
        }

    except Exception as exc:
        logger.exception("[youtube-bg] job=%s unexpected error during transcription", job_id)
        try:
            countdown = 60 * (2 ** self.request.retries)
            raise self.retry(exc=exc, countdown=countdown)
        except MaxRetriesExceededError:
            logger.error(
                "[youtube-bg] job=%s max retries exceeded, giving up on transcription",
                job_id,
            )
            return {
                "status": "failed",
                "reason": "max retries exceeded",
                "detail": str(exc),
            }
