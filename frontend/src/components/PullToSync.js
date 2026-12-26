import React, { useEffect, useRef, useState } from 'react';
import { getSelectedLeague, leagueSyncing, syncLeague } from '../services/api';

// Pull down from the top to sync the league from Yahoo / Fantrax. Hard to set off by accident (owner, 2026-12-26): one finger
// that starts with the page at its very top, a long pull (PULL), held there for HOLD, then let go. Nothing shows before SHOW.
const SHOW = 90, PULL = 220, HOLD = 300;   // px, px, ms
const POLL_MS = 4000, POLLS = 45;

// A sheet, a menu or a list scrolled inside the page keeps its own drag.
const ownsDrag = (el) => {
  for (; el && el !== document.body; el = el.parentElement) {
    const css = getComputedStyle(el);
    if (css.position === 'fixed' || (el.scrollTop > 0 && /auto|scroll/.test(css.overflowY))) return true;
  }
  return false;
};

// onSynced(whole, version): my roster (its version) is in, then (whole) the rest of the league. Keyed by league: a switch drops the old one's sync.
const PullToSync = ({ onSynced }) => {
  const [pull, setPull] = useState(0);
  const [armed, setArmed] = useState(false);
  const [note, setNote] = useState(null);   // {text, busy}
  const synced = useRef(onSynced);
  synced.current = onSynced;

  useEffect(() => {
    let start = null, timer = null, ready = false, busy = false, gone = false, noteTimer;
    const say = (text) => { setNote({ text }); noteTimer = setTimeout(() => setNote(null), 2500); };
    const sync = async () => {
      busy = true;
      clearTimeout(noteTimer);
      setNote({ text: 'Syncing', busy: true });
      try {
        const answer = await syncLeague(getSelectedLeague());
        if (gone) return;
        if (answer.status?.error) { say(answer.status.error === 'login' ? 'Login expired' : 'League site not answering'); return; }
        synced.current(false, answer.version);
        let rest = answer;
        if (answer.running) {
          for (let i = 0; rest.running && i < POLLS; i++) {
            await new Promise(r => setTimeout(r, POLL_MS));
            if (gone) return;
            rest = (await leagueSyncing().catch(() => null)) || { running: true };   // the phone slept or lost signal: ask again
          }
          synced.current(true);
        }
        say(rest.running || rest.failed ? 'Only your roster synced' : 'Synced');
      } catch (e) {
        if (!gone) say('Sync failed');
      } finally {
        busy = false;
      }
    };
    const disarm = () => { clearTimeout(timer); timer = null; ready = false; setArmed(false); };
    const reset = () => { disarm(); start = null; setPull(0); };
    const onStart = (e) => {
      reset();
      if (busy || e.touches.length !== 1 || window.scrollY > 0 || ownsDrag(e.target)) return;
      start = [e.touches[0].clientX, e.touches[0].clientY];
    };
    const onMove = (e) => {
      if (!start) return;
      const dy = e.touches[0].clientY - start[1];
      if (e.touches.length > 1 || Math.abs(e.touches[0].clientX - start[0]) > Math.max(40, dy)) { reset(); return; }
      setPull(Math.max(0, Math.min(dy, PULL)));
      if (dy < PULL) { if (timer) disarm(); } else if (!timer) timer = setTimeout(() => { ready = true; setArmed(true); }, HOLD);
    };
    const onEnd = () => { const go = ready; reset(); if (go) sync(); };
    window.addEventListener('touchstart', onStart, { passive: true });
    window.addEventListener('touchmove', onMove, { passive: true });
    window.addEventListener('touchend', onEnd);
    window.addEventListener('touchcancel', reset);
    return () => {
      gone = true;
      clearTimeout(timer); clearTimeout(noteTimer);
      window.removeEventListener('touchstart', onStart);
      window.removeEventListener('touchmove', onMove);
      window.removeEventListener('touchend', onEnd);
      window.removeEventListener('touchcancel', reset);
    };
  }, []);

  if (pull < SHOW && !note) return null;
  const pulling = pull >= SHOW;
  return (
    <div role="status" className="fixed left-1/2 -translate-x-1/2 z-[60] flex items-center gap-2 rounded-full border border-gray-600 bg-gray-800 px-3 py-1.5 text-xs text-gray-200 shadow-xl pointer-events-none"
         style={{ top: 'calc(env(safe-area-inset-top) + 0.75rem)' }}>
      {pulling ? (
        <span className="h-1 w-16 rounded-full bg-gray-700 overflow-hidden">
          <span className={`block h-full ${armed ? 'bg-nba-orange' : 'bg-gray-400'}`} style={{ width: `${(pull - SHOW) / (PULL - SHOW) * 100}%` }} />
        </span>
      ) : note.busy && <span className="h-3 w-3 rounded-full border-2 border-gray-600 border-t-nba-orange animate-spin" />}
      {!pulling ? note.text : armed ? 'Let go to sync' : pull >= PULL ? 'Hold' : 'Pull to sync'}
    </div>
  );
};

export default PullToSync;
