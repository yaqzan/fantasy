import React, { useState } from 'react';
import {
  createFantasyTeam, deleteFantasyTeam, updateFantasyTeam, eliminateFantasyTeam, restoreFantasyTeam, errorMessage,
} from '../services/api';

const inputClass = 'w-full px-3 py-2 bg-gray-700 border border-gray-600 rounded-md text-white focus:outline-none focus:ring-2 focus:ring-nba-orange';

// Add or edit a fantasy team (Standings tab). team = null adds one. Teams normally come from the platform syncs; this is
// for renames, a team the sync can't see, deletes, and guillotine eliminations (Eliminate / Undo).
const TeamEditModal = ({ team, playerCount = 0, guillotine, onClose, onSaved }) => {
  const [name, setName] = useState(team?.name || '');
  const [abbrev, setAbbrev] = useState(team?.abbreviation || '');
  const [busy, setBusy] = useState(false);

  const run = async (action, failure) => {
    try {
      setBusy(true);
      const result = await action();
      if (result?.skipped?.length) alert(`Restored. Not given back (on another team now): ${result.skipped.join(', ')}`);
      onSaved();
    } catch (error) {
      alert(`${failure}: ${errorMessage(error)}`);
    } finally {
      setBusy(false);
    }
  };

  const save = (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    const body = { name: name.trim(), abbreviation: abbrev.trim() || null };
    run(() => (team ? updateFantasyTeam(team.id, body) : createFantasyTeam(body)), team ? 'Error updating team' : 'Error creating team');
  };
  const remove = () => {
    if (!window.confirm(`Delete ${team.name}${playerCount ? ` and its ${playerCount} rostered players` : ''} from this league?`)) return;
    run(() => deleteFantasyTeam(team.id), 'Error deleting team');
  };
  const eliminate = () => {
    const stage = window.prompt(
      `Eliminate ${team.name}? Its ${playerCount} players become free agents. After which stage? (blank = the last one that ended)`, '');
    if (stage === null) return;
    run(() => eliminateFantasyTeam(team.id, parseInt(stage, 10) || null), 'Error eliminating team');
  };
  const restore = () => run(() => restoreFantasyTeam(team.id), 'Error restoring team');

  return (
    <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50 p-3" onClick={onClose}>
      <div className="bg-gray-800 rounded-lg p-4 sm:p-6 w-full max-w-md max-h-full overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <h3 className="text-lg font-semibold text-white mb-4">{team ? 'Edit team' : 'Add team'}</h3>
        <form onSubmit={save}>
          <label className="block text-sm font-medium text-gray-300 mb-2">Team name *</label>
          <input type="text" value={name} onChange={(e) => setName(e.target.value)} className={`${inputClass} mb-4`} required autoFocus />
          <label className="block text-sm font-medium text-gray-300 mb-2">Abbreviation (optional)</label>
          <input type="text" value={abbrev} onChange={(e) => setAbbrev(e.target.value)} className={`${inputClass} mb-6`} placeholder="e.g., LAL" maxLength="10" />
          <div className="flex flex-wrap justify-end gap-3">
            {team && <button type="button" onClick={remove} className="mr-auto text-sm text-red-400 hover:text-red-300" disabled={busy}>Delete team</button>}
            {team && guillotine && (team.eliminated_stage ? (
              <button type="button" onClick={restore} className="text-sm text-gray-300 hover:text-white" disabled={busy}
                      title={`Eliminated after stage ${team.eliminated_stage}; gives back its players unless another team has them`}>
                Undo elimination
              </button>
            ) : (
              <button type="button" onClick={eliminate} className="text-sm text-red-400 hover:text-red-300" disabled={busy}>Eliminate</button>
            ))}
            <button type="button" onClick={onClose} className="btn-secondary" disabled={busy}>Cancel</button>
            <button type="submit" className="btn-primary" disabled={busy}>{busy ? 'Saving...' : team ? 'Save' : 'Add team'}</button>
          </div>
        </form>
      </div>
    </div>
  );
};

export default TeamEditModal;
