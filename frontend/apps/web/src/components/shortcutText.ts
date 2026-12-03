/** Mac 기호 단축키(⌘⇧⌥⌃↵)를 모든 OS에서 Ctrl+/Shift+/Alt+ 글자로 보여 준다. 이미 글자면 그대로. */
export function shortcutText(s: string): string {
  return s
    .replace(/⌘/g, 'Ctrl+')
    .replace(/⌃/g, 'Ctrl+')
    .replace(/⇧/g, 'Shift+')
    .replace(/⌥/g, 'Alt+')
    .replace(/↵/g, 'Enter');
}
