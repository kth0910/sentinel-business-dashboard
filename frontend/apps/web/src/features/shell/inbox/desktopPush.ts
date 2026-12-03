
// Inbox items also appear as browser notifications — when the user allowed them (asked on the first click, or
// "Enable desktop notifications" in Inbox › More actions) and Settings › Notifications keeps desktop notifications
// on (space_view.notify_desktop, on by default).
import type { BlockRecord, NotificationRecord, UserRecord } from '@nc/shared/records.ts';
import { records } from '../../../lib/store/records.ts';
import { currentSpaceView, useSession } from '../../../lib/store/session.ts';
import { openPage } from '../../../lib/router.ts';
import { pageTitle } from '../../page/pageActions.ts';

const seen = new Set<string>();
let installed = false;

export function desktopPushSupported(): boolean {
  return typeof window !== 'undefined' && 'Notification' in window;
}

export function desktopPushState(): 'granted' | 'denied' | 'default' | 'unsupported' {
  return desktopPushSupported() ? Notification.permission : 'unsupported';
}

export async function enableDesktopPush(): Promise<boolean> {
  if (!desktopPushSupported()) return false;
  const r = await Notification.requestPermission();
  return r === 'granted';
}

function text(n: NotificationRecord): { title: string; body: string } {
  const actor = records.get<UserRecord>('lit_user', n.actor_id);
  const who = actor?.name || actor?.email || '누군가';
  const a = (n.activity ?? {}) as Record<string, any>;
  const page = records.get<BlockRecord>('block', (a.page_id as string) ?? n.navigable_block_id);
  const title = pageTitle(page) || '페이지';
  switch (n.type) {
    case 'mention':
    case 'property_mention':
      return { title: `${who}님이 ${title}에서 회원님을 멘션했습니다`, body: a.text ?? '' };
    case 'comment':
      return { title: a.kind === 'reaction' ? `${who}님이 ${title}에 반응을 남겼습니다` : `${who}님이 ${title}에 댓글을 남겼습니다`, body: a.text ?? '' };
    case 'invite':
      return { title: `${who}님이 ${title}에 회원님을 초대했습니다`, body: '' };
    case 'reminder':
      return { title: `${title} 리마인더`, body: a.text ?? a.date_text ?? '' };
    case 'access_requested':
      return { title: `${who}님이 ${title}에 대한 액세스 권한을 요청했습니다`, body: a.message ?? '' };
    default:
      return { title: `${who}님이 ${title}을(를) 업데이트했습니다`, body: '' };
  }
}

export function installDesktopPush() {
  if (installed || !desktopPushSupported()) return;
  installed = true;
  // 기본으로 켠다: 아직 묻지 않은 브라우저면 첫 클릭 때 권한을 묻는다(브라우저는 사용자 동작 안에서만 묻게 한다).
  // http(보안 아님) 주소에서는 브라우저가 늘 denied라 묻지도 못한다.
  if (Notification.permission === 'default') {
    window.addEventListener('pointerdown', () => { if (Notification.permission === 'default') void Notification.requestPermission(); }, { once: true, capture: true });
  }
  for (const n of records.all<NotificationRecord>('notification')) seen.add(n.id);
  records.subscribeAll((keys) => {
    for (const k of keys) {
      if (!k.startsWith('notification:')) continue;
      const id = k.slice('notification:'.length);
      if (seen.has(id)) continue;
      seen.add(id);
      const n = records.get<NotificationRecord>('notification', id);
      const me = useSession.getState().userId;
      if (!n || n.user_id !== me || n.read || n.archived || Date.now() - n.created_time > 60_000) continue;
      if (Notification.permission !== 'granted' || currentSpaceView()?.notify_desktop === false) continue;
      if (!document.hidden && document.hasFocus()) continue;
      const { title, body } = text(n);
      try {
        const note = new Notification(title, { body: body.slice(0, 200), tag: n.id });
        note.onclick = () => {
          window.focus();
          const pid = ((n.activity as { page_id?: string } | undefined)?.page_id) ?? n.navigable_block_id;
          if (pid) openPage(pid);
          note.close();
        };
      } catch {
        /* notifications blocked by the browser */
      }
    }
  });
}
