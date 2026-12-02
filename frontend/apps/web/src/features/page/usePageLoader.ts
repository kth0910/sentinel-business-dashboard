// Loads a page's record chunk (blocks, collections, views, users) once per page id; refreshes on resync.
import { useEffect, useState } from 'react';
import { api } from '../../lib/api.ts';
import { records } from '../../lib/store/records.ts';

const loadedPages = new Map<string, Promise<boolean>>();
// pages whose access was lost while open (realtime page_access_lost): their cached records are stale,
// so they stay 'lost' until a load returns the page again (access regained)
const lostPages = new Set<string>();

export function loadPage(pageId: string, force = false): Promise<boolean> {
  if (!force && loadedPages.has(pageId)) return loadedPages.get(pageId)!;
  const p: Promise<boolean> = api('loadPage', { pageId })
    .then((res) => {
      records.mergeRecordMap(res.recordMap);
      const ok = !!res.recordMap?.block?.[pageId];
      // a load started before the loss (no longer the current one) says nothing about access now
      if (ok && loadedPages.get(pageId) === p && lostPages.delete(pageId)) {
        window.dispatchEvent(new CustomEvent('nc:page-regained', { detail: pageId }));
      }
      return ok;
    })
    .catch(() => false);
  loadedPages.set(pageId, p);
  p.then((ok) => { if (!ok) loadedPages.delete(pageId); });
  return p;
}

export function invalidatePage(pageId: string) {
  loadedPages.delete(pageId);
}

type PageLoadState = 'loading' | 'ok' | 'missing' | 'lost';

function cachedState(pageId: string): PageLoadState {
  return lostPages.has(pageId) ? 'lost' : records.get('block', pageId) ? 'ok' : 'loading';
}

/** Returns 'loading' | 'ok' | 'missing' | 'lost'. Uses cached records immediately when present.
 * 'lost': the server said this page is no longer readable (realtime page_access_lost). */
export function usePageLoader(pageId: string | null): PageLoadState {
  const [state, setState] = useState<PageLoadState>(() => (pageId ? cachedState(pageId) : 'loading'));
  useEffect(() => {
    if (!pageId) return;
    let alive = true;
    setState(cachedState(pageId)); // also leaves 'lost' of the previous page
    void loadPage(pageId).then((ok) => {
      if (alive) setState(lostPages.has(pageId) ? 'lost' : ok || records.get('block', pageId) ? 'ok' : 'missing');
    });
    const onResync = () => void loadPage(pageId, true);
    const onLost = (e: Event) => {
      if ((e as CustomEvent<string>).detail !== pageId) return;
      lostPages.add(pageId);
      invalidatePage(pageId);
      setState('lost');
    };
    const onRegained = (e: Event) => {
      if ((e as CustomEvent<string>).detail === pageId) setState('ok');
    };
    window.addEventListener('nc:resync', onResync);
    window.addEventListener('nc:page-access-lost', onLost);
    window.addEventListener('nc:page-regained', onRegained);
    return () => {
      alive = false;
      window.removeEventListener('nc:resync', onResync);
      window.removeEventListener('nc:page-access-lost', onLost);
      window.removeEventListener('nc:page-regained', onRegained);
    };
  }, [pageId]);
  return state;
}
