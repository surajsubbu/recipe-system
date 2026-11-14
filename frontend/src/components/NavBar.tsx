"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useAuth } from "@clerk/nextjs";
import { usersApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  BookOpenIcon,
  HomeIcon,
  BeakerIcon,
  BookmarkIcon,
  UserCircleIcon,
  ArrowRightStartOnRectangleIcon,
  ShoppingCartIcon,
  CalendarIcon,
  PlusCircleIcon,
  ShieldCheckIcon,
  Squares2X2Icon,
  XMarkIcon,
} from "@heroicons/react/24/outline";
import {
  BookOpenIcon as BookOpenSolid,
  HomeIcon as HomeSolid,
  BeakerIcon as BeakerSolid,
  BookmarkIcon as BookmarkSolid,
} from "@heroicons/react/24/solid";
import { useUser, useClerk } from "@clerk/nextjs";

const NAV_ITEMS = [
  {
    href: "/",
    label: "Home",
    icon: HomeIcon,
    activeIcon: HomeSolid,
    isActive: (p: string) => p === "/",
  },
  {
    href: "/recipes",
    label: "Recipes",
    icon: BookOpenIcon,
    activeIcon: BookOpenSolid,
    isActive: (p: string) => p === "/recipes" || p.startsWith("/recipe/"),
  },
  {
    href: "/pantry",
    label: "Pantry",
    icon: BeakerIcon,
    activeIcon: BeakerSolid,
    isActive: (p: string) => p.startsWith("/pantry"),
  },
  {
    href: "/collections",
    label: "Saved",
    icon: BookmarkIcon,
    activeIcon: BookmarkSolid,
    isActive: (p: string) => p.startsWith("/collections"),
  },
];

const SECONDARY_ITEMS = [
  { href: "/add", label: "Add Recipe", icon: PlusCircleIcon },
  { href: "/shopping-list", label: "Shopping List", icon: ShoppingCartIcon },
  { href: "/meal-plan", label: "Meal Plan", icon: CalendarIcon },
];

// Phone bottom bar: 4 tabs + "More" (the rest lives in a sheet)
const MOBILE_TABS = NAV_ITEMS.filter((i) => i.href !== "/collections");
const MORE_ITEMS = [
  { href: "/add", label: "Add Recipe", icon: PlusCircleIcon },
  { href: "/meal-plan", label: "Meal Plan", icon: CalendarIcon },
  { href: "/collections", label: "Collections", icon: BookmarkIcon },
];

// Pages that render without the app chrome
const HIDDEN_ON = ["/cook/", "/sign-in", "/sign-up"];

export function NavBar() {
  const pathname = usePathname();
  const router = useRouter();
  const { user } = useUser();
  const { signOut } = useClerk();
  const { getToken, isSignedIn } = useAuth();
  const [backendAdmin, setBackendAdmin] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);

  // The backend is the source of truth for roles (set via Clerk metadata or the Admin page)
  useEffect(() => {
    if (!isSignedIn) return;
    let cancelled = false;
    getToken()
      .then((token) => usersApi.me(token))
      .then((me) => !cancelled && setBackendAdmin(me.role === "admin"))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [isSignedIn]); // eslint-disable-line react-hooks/exhaustive-deps

  // Close the sheet whenever the route changes
  useEffect(() => setMoreOpen(false), [pathname]);

  if (HIDDEN_ON.some((p) => pathname.startsWith(p))) return null;

  const isAdmin =
    backendAdmin || (user?.publicMetadata as { role?: string })?.role === "admin";
  const moreActive =
    MORE_ITEMS.some((i) => pathname.startsWith(i.href)) || pathname === "/admin";

  async function handleSignOut() {
    await signOut();
    router.push("/sign-in");
  }

  return (
    <>
    {/* ── "More" sheet (mobile only) ───────────────────────── */}
    {moreOpen && (
      <div className="fixed inset-0 z-50 md:hidden" role="dialog" aria-modal="true" aria-label="More">
        <button
          className="absolute inset-0 bg-black/60 backdrop-blur-[2px]"
          aria-label="Close menu"
          onClick={() => setMoreOpen(false)}
        />
        <div
          className="absolute bottom-0 left-0 right-0 animate-fade-up rounded-t-2xl border-t border-primary/20 bg-card px-3 pt-3"
          style={{ paddingBottom: "calc(4.5rem + env(safe-area-inset-bottom, 0px))" }}
        >
          <div className="mb-2 flex items-center justify-between px-2">
            <span className="font-heading text-sm font-bold uppercase tracking-widest text-primary">More</span>
            <button
              onClick={() => setMoreOpen(false)}
              className="flex h-9 w-9 items-center justify-center rounded-lg text-muted-foreground hover:text-foreground"
              aria-label="Close"
            >
              <XMarkIcon className="h-5 w-5" aria-hidden="true" />
            </button>
          </div>
          <ul className="grid grid-cols-3 gap-2">
            {[...MORE_ITEMS, ...(isAdmin ? [{ href: "/admin", label: "Admin", icon: ShieldCheckIcon }] : [])].map(
              ({ href, label, icon: Icon }) => {
                const active = pathname.startsWith(href);
                return (
                  <li key={href}>
                    <Link
                      href={href}
                      className={cn(
                        "flex flex-col items-center gap-1.5 rounded-xl border px-2 py-3 text-xs font-medium transition-colors",
                        active
                          ? "border-primary/50 bg-primary/10 text-primary"
                          : "border-border bg-muted/40 text-foreground hover:border-primary/40"
                      )}
                    >
                      <Icon className="h-6 w-6" aria-hidden="true" />
                      {label}
                    </Link>
                  </li>
                );
              }
            )}
            <li>
              <button
                onClick={handleSignOut}
                className="flex w-full flex-col items-center gap-1.5 rounded-xl border border-border bg-muted/40 px-2 py-3 text-xs font-medium text-red-400 hover:border-red-400/40"
              >
                <ArrowRightStartOnRectangleIcon className="h-6 w-6" aria-hidden="true" />
                Sign out
              </button>
            </li>
          </ul>
        </div>
      </div>
    )}

    {/* ── Bottom nav (mobile only) ─────────────────────────── */}
    <nav
      className="fixed bottom-0 left-0 right-0 z-50 flex items-stretch border-t border-primary/10 bg-card/98 backdrop-blur-sm md:hidden"
      style={{ paddingBottom: "env(safe-area-inset-bottom, 0px)" }}
    >
      {MOBILE_TABS.map(({ href, label, icon: Icon, activeIcon: ActiveIcon, isActive }) => {
        const active = isActive(pathname) && !moreOpen;
        return (
          <Link
            key={href}
            href={href}
            className={cn(
              "flex flex-1 flex-col items-center justify-center gap-0.5 py-2 text-xs transition-colors",
              active ? "text-primary" : "text-muted-foreground"
            )}
            aria-current={active ? "page" : undefined}
          >
            {active ? (
              <ActiveIcon className="h-5 w-5" aria-hidden="true" />
            ) : (
              <Icon className="h-5 w-5" aria-hidden="true" />
            )}
            <span className="text-[10px] font-medium">{label}</span>
          </Link>
        );
      })}
      <Link
        href="/shopping-list"
        className={cn(
          "flex flex-1 flex-col items-center justify-center gap-0.5 py-2 text-xs transition-colors",
          pathname === "/shopping-list" && !moreOpen ? "text-primary" : "text-muted-foreground"
        )}
      >
        <ShoppingCartIcon className="h-5 w-5" aria-hidden="true" />
        <span className="text-[10px] font-medium">List</span>
      </Link>
      <button
        onClick={() => setMoreOpen((o) => !o)}
        className={cn(
          "flex flex-1 flex-col items-center justify-center gap-0.5 py-2 text-xs transition-colors",
          moreOpen || moreActive ? "text-primary" : "text-muted-foreground"
        )}
        aria-expanded={moreOpen}
        aria-haspopup="dialog"
      >
        <Squares2X2Icon className="h-5 w-5" aria-hidden="true" />
        <span className="text-[10px] font-medium">More</span>
      </button>
    </nav>

    {/* ── Sidebar (desktop only) ───────────────────────────── */}
    <nav className="fixed left-0 top-0 bottom-0 z-50 hidden w-56 flex-col border-r border-primary/10 bg-card/98 backdrop-blur-sm md:flex">
      {/* App header */}
      <div className="flex items-center gap-2.5 border-b border-border px-3 py-5 md:px-4">
        <span className="flex-shrink-0 text-xl">⚡</span>
        <span className="hidden truncate font-heading text-lg font-bold uppercase tracking-widest text-primary md:block">
          Recipes
        </span>
      </div>

      {/* Nav items */}
      <ul className="flex flex-1 flex-col gap-0.5 overflow-y-auto p-2">
        {NAV_ITEMS.map(({ href, label, icon: Icon, activeIcon: ActiveIcon, isActive }) => {
          const active = isActive(pathname);
          return (
            <li key={href}>
              <Link
                href={href}
                title={label}
                className={cn(
                  "flex items-center gap-3 border-l-2 px-3 py-2.5 transition-all duration-150",
                  active
                    ? "border-primary bg-primary/5 text-primary"
                    : "border-transparent text-muted-foreground hover:bg-accent hover:text-foreground"
                )}
                aria-current={active ? "page" : undefined}
              >
                {active ? (
                  <ActiveIcon className="h-5 w-5 flex-shrink-0" aria-hidden="true" />
                ) : (
                  <Icon className="h-5 w-5 flex-shrink-0" aria-hidden="true" />
                )}
                <span className="hidden text-sm font-medium md:inline">{label}</span>
              </Link>
            </li>
          );
        })}

        {/* Divider */}
        <li className="my-1.5">
          <div className="h-px bg-border" />
        </li>

        {/* Secondary items */}
        {SECONDARY_ITEMS.map(({ href, label, icon: Icon }) => {
          const active = pathname === href;
          return (
            <li key={href}>
              <Link
                href={href}
                title={label}
                className={cn(
                  "flex items-center gap-3 border-l-2 px-3 py-2.5 transition-all duration-150",
                  active
                    ? "border-primary bg-primary/5 text-primary"
                    : "border-transparent text-muted-foreground hover:bg-accent hover:text-foreground"
                )}
              >
                <Icon className="h-5 w-5 flex-shrink-0" aria-hidden="true" />
                <span className="hidden text-sm font-medium md:inline">{label}</span>
              </Link>
            </li>
          );
        })}

        {isAdmin && (
          <li>
            <Link
              href="/admin"
              title="Admin"
              className={cn(
                "flex items-center gap-3 border-l-2 px-3 py-2.5 transition-all duration-150",
                pathname === "/admin"
                  ? "border-primary bg-primary/5 text-primary"
                  : "border-transparent text-muted-foreground hover:bg-accent hover:text-foreground"
              )}
            >
              <ShieldCheckIcon className="h-5 w-5 flex-shrink-0" aria-hidden="true" />
              <span className="hidden text-sm font-medium md:inline">Admin</span>
            </Link>
          </li>
        )}
      </ul>

      {/* User section */}
      <div className="border-t border-border p-2">
        {/* User info — desktop only */}
        {user && (
          <div className="mb-1 hidden items-center gap-2.5 rounded-xl px-3 py-2 md:flex">
            {user.imageUrl ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={user.imageUrl}
                alt={user.fullName ?? "Avatar"}
                className="h-7 w-7 flex-shrink-0 rounded-full object-cover"
              />
            ) : (
              <UserCircleIcon className="h-7 w-7 flex-shrink-0 text-muted-foreground" />
            )}
            <div className="min-w-0">
              <p className="truncate text-xs font-semibold text-foreground">
                {user.fullName ?? user.username ?? "User"}
              </p>
              <p className="truncate text-xs text-muted-foreground">
                {user.primaryEmailAddress?.emailAddress}
              </p>
            </div>
          </div>
        )}

        <button
          onClick={handleSignOut}
          title="Sign out"
          className="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-muted-foreground transition-colors hover:bg-red-500/10 hover:text-red-400"
        >
          <ArrowRightStartOnRectangleIcon className="h-5 w-5 flex-shrink-0" aria-hidden="true" />
          <span className="hidden text-sm font-medium md:inline">Sign out</span>
        </button>
      </div>
    </nav>
    </>
  );
}
