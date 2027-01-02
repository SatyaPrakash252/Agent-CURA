'use client';

import { useEffect, useRef } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { getReducedMotionSnapshot } from '@/lib/reducedMotion';

type StartViewTransitionFn = (
  updateCallback: () => Promise<void> | void
) => unknown;

/**
 * Wraps same-origin Next.js App Router link navigations in a 180ms
 * document.startViewTransition cross-fade when supported and reduced motion
 * is off. Navigates instantaneously otherwise.
 */
export function ViewTransitionController() {
  const router = useRouter();
  const pathname = usePathname();
  const pendingResolveRef = useRef<(() => void) | null>(null);
  const timeoutRef = useRef<number | null>(null);

  // Release pending view-transition barrier as soon as the new pathname renders.
  useEffect(() => {
    if (pendingResolveRef.current) {
      pendingResolveRef.current();
    }
  }, [pathname]);

  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      if (
        e.defaultPrevented ||
        e.button !== 0 ||
        e.metaKey ||
        e.ctrlKey ||
        e.shiftKey ||
        e.altKey
      ) {
        return;
      }

      const target = e.target as Element | null;
      const anchor = target?.closest('a[href]') as HTMLAnchorElement | null;
      if (!anchor) return;
      if (anchor.hasAttribute('download')) return;
      if (anchor.target && anchor.target !== '_self') return;

      let url: URL;
      try {
        url = new URL(anchor.href, window.location.href);
      } catch {
        return;
      }

      if (url.origin !== window.location.origin) return;
      if (url.pathname === pathname) return;

      const startVT = (
        document as unknown as { startViewTransition?: StartViewTransitionFn }
      ).startViewTransition;
      if (typeof startVT !== 'function' || getReducedMotionSnapshot()) {
        return;
      }

      // Cancel any interrupted prior transition immediately (Section 4.1 #5).
      if (pendingResolveRef.current) {
        pendingResolveRef.current();
      }

      e.preventDefault();
      const nextHref = `${url.pathname}${url.search}${url.hash}`;

      startVT.call(document, () => {
        return new Promise<void>((resolve) => {
          const finish = () => {
            if (timeoutRef.current !== null) {
              window.clearTimeout(timeoutRef.current);
              timeoutRef.current = null;
            }
            if (pendingResolveRef.current === finish) {
              pendingResolveRef.current = null;
            }
            resolve();
          };
          pendingResolveRef.current = finish;
          timeoutRef.current = window.setTimeout(finish, 350);
          router.push(nextHref);
        });
      });
    };

    document.addEventListener('click', handleClick, { capture: true });
    return () => {
      document.removeEventListener('click', handleClick, { capture: true });
      if (pendingResolveRef.current) {
        pendingResolveRef.current();
      }
    };
  }, [pathname, router]);

  return null;
}

export default ViewTransitionController;
