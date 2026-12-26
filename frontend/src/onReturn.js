// Runs fn when the owner comes back to the app: the phone app or tab shows again, or its window gets the focus back. Returns the undo.
export default function onReturn(fn) {
  const back = () => { if (!document.hidden) fn(); };
  document.addEventListener('visibilitychange', back);
  window.addEventListener('focus', back);
  return () => { document.removeEventListener('visibilitychange', back); window.removeEventListener('focus', back); };
}
