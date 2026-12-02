// Loads a page's record chunk (blocks, collections, views, users) once per page id; refreshes on resync.
import { useEffect, useState } from 'react';
import { api } from '../../lib/api.ts';
import { records } from '../../lib/store/records.ts';

const loadedPages = new Map<string, Promise<boolean>>();

export function loadPage(pageId: string, force = false): Promise<boolean> {
  if (!force && loadedPages.has(pageId)) return loadedPages.get(pageId)!;
  const p = api('loadPage', { pageId })
    .then((res) => {
      records.mergeRecordMap(res.recordMap);
      return !!res.recordMap?.block?.[pageId];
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

/** Returns 'loading' | 'ok' | 'missing' | 'lost'. Uses cached records immediately when present.
 * 'lost': the server said this open page is no longer readable (realtime page_access_lost). */
export function usePageLoader(pageId: string | null): PageLoadState {
  const [state, setState] = useState<PageLoadState>(() => (pageId && records.get('block', pageId) ? 'ok' : 'loading'));
  useEffect(() => {
    if (!pageId) return;
    let alive = true;
    let lost = false;
    setState(records.get('block', pageId) ? 'ok' : 'loading'); // also leaves 'lost' of the previous page
    void loadPage(pageId).then((ok) => {
      if (alive && !lost) setState(ok || records.get('block', pageId) ? 'ok' : 'missing');
    });
    const onResync = () => void loadPage(pageId, true);
    const onLost = (e: Event) => {
      if ((e as CustomEvent<string>).detail !== pageId) return;
      lost = true;
      invalidatePage(pageId);
      setState('lost');
    };
    window.addEventListener('nc:resync', onResync);
    window.addEventListener('nc:page-access-lost', onLost);
    return () => {
      alive = false;
      window.removeEventListener('nc:resync', onResync);
      window.removeEventListener('nc:page-access-lost', onLost);
    };
  }, [pageId]);
  return state;
}
