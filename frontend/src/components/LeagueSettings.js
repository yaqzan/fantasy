import React, { useState } from 'react';
import { createLeague, updateLeague, deleteLeague, generateWeeks, errorMessage } from '../services/api';

const inputClass = 'w-full px-3 py-2 bg-gray-700 border border-gray-600 rounded-md text-white text-sm focus:outline-none focus:ring-2 focus:ring-nba-orange';
const labelClass = 'block text-xs font-medium text-gray-400 mb-1';

const Section = ({ title, children }) => (
  <div className="mb-5">
    <h4 className="text-sm font-semibold text-nba-orange mb-2">{title}</h4>
    {children}
  </div>
);

const get = (settings, path) => path.split('.').reduce((node, key) => node?.[key], settings);
const put = (settings, path, value) => {
  const [group, key] = path.split('.');
  return key ? { ...settings, [group]: { ...settings[group], [key]: value } } : { ...settings, [group]: value };
};
const empty = (v) => !v || v === '0' || (Array.isArray(v) && !v.length);

// Who keeps a synced rule: the platform, or the owner once he changes it (pinned; the x hands it back).
const SyncTag = ({ path, rule, settings, onRelease }) => {
  if (!rule?.synced.includes(settings.platform)) return null;
  return settings.pinned.includes(path)
    ? <button type="button" onClick={() => onRelease(path)} className="ml-1 text-amber-300 hover:text-white" title="Yours: the sync leaves it alone. Click to follow the platform again">yours &times;</button>
    : <span className="ml-1 text-gray-500" title={`Kept current from ${settings.platform}; your change overrides it`}>synced</span>;
};

const NumberField = ({ label, value, onChange, min = 0, max, step, title }) => (
  <div title={title}>
    <label className={labelClass}>{label}</label>
    <input type="number" min={min} max={max} step={step} value={value} onChange={(e) => onChange(e.target.value)} className={inputClass} />
  </div>
);

// One rule of the rulebook (league_rules.py) as a form field.
const RuleField = ({ rule, value, onChange, tag, list }) => {
  let input;
  if (rule.choices.length) {
    input = (
      <select value={String(value)} onChange={(e) => onChange(rule.choices.find(([v]) => String(v) === e.target.value)[0])} className={inputClass}>
        {rule.choices.map(([v, label]) => <option key={String(v)} value={String(v)}>{label}</option>)}
      </select>
    );
  } else {
    const number = rule.kind === 'int' || rule.kind === 'float';
    const type = number ? 'number' : { date: 'date', datetime: 'datetime-local' }[rule.kind] || 'text';
    input = <input type={type} min={number ? rule.min ?? undefined : undefined} max={number ? rule.max ?? undefined : undefined} step={rule.kind === 'float' ? 'any' : undefined}
      value={Array.isArray(value) ? value.join(', ') : value ?? ''} onChange={(e) => onChange(e.target.value)} className={inputClass} list={list} />;
  }
  return <div title={rule.help || undefined}><label className={labelClass}>{rule.label}{tag}</label>{input}</div>;
};

// Create or edit a league: its rules, matchup schedule and notes. Teams are managed in the Team Manager. The fields come from
// the rulebook (`rules`, league_rules.schema()): a rule added there shows up here. Only lists get their own editor below.
// The starting-slot editor counts each slot type; whatever is left of the active spots is UTIL.
const POSITION_SLOTS = ['PG', 'SG', 'G', 'SF', 'PF', 'F', 'C'];
const slotCounts = (slots) => Object.fromEntries(POSITION_SLOTS.map(s => [s, (slots || []).filter(x => x === s).length]));

const LeagueSettings = ({ mode, league, leagues, catalog, defaults, rules = [], pointStats = {}, defaultPoints = {}, teams = [], onClose, onSaved, onDeleted }) => {
  const initial = mode === 'edit' ? league.settings : defaults;
  const [name, setName] = useState(mode === 'edit' ? league.name : '');
  const [opened] = useState(() => JSON.parse(JSON.stringify(initial)));   // the save says what was changed from this
  const [settings, setSettings] = useState(opened);
  const [slots, setSlots] = useState(() => slotCounts(initial.roster?.slots));
  const positionSlots = POSITION_SLOTS.reduce((n, s) => n + (Number(slots[s]) || 0), 0);
  const [copyFrom, setCopyFrom] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const set = (path, value) => setSettings(prev => put(prev, path, value));
  const tag = (path) => <SyncTag path={path} rule={rules.find(r => r.path === path)} settings={settings} onRelease={(p) => set('pinned', settings.pinned.filter(x => x !== p))} />;
  const fields = (section) => rules
    .filter(r => r.section === section && r.needs.every(([path, want]) => want === null ? !empty(get(settings, path)) : get(settings, path) === want))
    .map(r => <RuleField key={r.path} rule={r} value={get(settings, r.path)} tag={tag(r.path)} list={r.path === 'my_team' ? 'league-team-abvs' : undefined}
      onChange={(v) => r.path === 'scoring.type' ? setScoring(v) : set(r.path, v)} />);


  const toggleCategory = (key) => {
    const has = settings.categories.includes(key);
    set('categories', has ? settings.categories.filter(c => c !== key) : [...settings.categories, key]);
  };

  const isPoints = settings.scoring.type === 'points';
  const setScoring = (type) => setSettings(prev => ({
    ...prev,
    scoring: { ...prev.scoring, type, points: type === 'points' && !Object.keys(prev.scoring.points).length ? { ...defaultPoints } : prev.scoring.points },
  }));
  const setPoint = (stat, value) => setSettings(prev => ({ ...prev, scoring: { ...prev.scoring, points: { ...prev.scoring.points, [stat]: value } } }));

  const setWeek = (index, field, value) => {
    const schedule = settings.schedule.map((week, i) => i === index ? (field === 0 ? [value, week[1]] : [week[0], value]) : week);
    set('schedule', schedule);
  };

  const fillWeeks = async () => {
    if (settings.schedule.length && !window.confirm('Replace the current schedule with blank weeks from the NBA calendar?')) return;
    try {
      const data = await generateWeeks();
      set('schedule', data.weeks);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const save = async (e) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const active = Number(settings.roster.active) || 0;
      const positionList = POSITION_SLOTS.flatMap(s => Array(Math.max(Number(slots[s]) || 0, 0)).fill(s));
      const rosterSlots = positionList.length ? [...positionList, ...Array(Math.max(active - positionList.length, 0)).fill('UTIL')] : [];
      const toSave = put(settings, 'roster.slots', rosterSlots);
      const saved = mode === 'edit'
        ? await updateLeague(league.id, name, toSave, opened)
        : await createLeague(name, toSave, copyFrom || null);
      onSaved(saved.id);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const remove = async () => {
    if (!window.confirm(`Delete ${league.name} and its teams? This cannot be undone.`)) return;
    try {
      await deleteLeague(league.id);
      onDeleted(league.id);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const teamAbbreviations = teams.map(t => t.abbreviation).filter(Boolean);

  return (
    <div className="fixed inset-0 bg-black bg-opacity-60 flex items-start justify-center z-50 overflow-y-auto py-3 px-2 sm:py-8 sm:px-4">
      <form onSubmit={save} className="bg-gray-800 rounded-lg p-4 sm:p-6 w-full max-w-3xl shadow-2xl">
        <div className="flex items-center justify-between mb-5">
          <h3 className="text-xl font-semibold text-white">{mode === 'edit' ? 'League settings' : 'New league'}</h3>
          <button type="button" onClick={onClose} className="text-gray-400 hover:text-white text-2xl leading-none">&times;</button>
        </div>

        <Section title="League">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="sm:col-span-2">
              <label className={labelClass}>Name</label>
              <input value={name} onChange={(e) => setName(e.target.value)} className={inputClass} placeholder="e.g. Office League 2026-27" required />
            </div>
            {fields('League')}
            {mode === 'create' && leagues.length > 0 && (
              <div className="sm:col-span-3">
                <label className={labelClass}>Copy teams from (names only, rosters start empty)</label>
                <select value={copyFrom} onChange={(e) => setCopyFrom(e.target.value)} className={inputClass}>
                  <option value="">Start with no teams</option>
                  {leagues.map(l => <option key={l.id} value={l.id}>{l.name}</option>)}
                </select>
              </div>
            )}
          </div>
        </Section>

        <Section title="Scoring">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-3">{fields('Scoring')}</div>
          {isPoints ? (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {Object.entries(pointStats).map(([stat, label]) => (
                  <NumberField key={stat} label={label} step="any" min={-100} value={settings.scoring.points[stat] ?? ''} onChange={(v) => setPoint(stat, v)} />
                ))}
              </div>
              <p className="text-xs text-gray-500 mt-2">Points per unit; blank = not scored{tag('scoring.points')}</p>
            </>
          ) : (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                {catalog.filter(cat => cat.key !== 'FPTS').map(cat => (
                  <label key={cat.key} title={cat.name} className={`flex items-center gap-2 px-2 py-1.5 rounded border text-sm cursor-pointer ${
                    settings.categories.includes(cat.key) ? 'border-nba-orange bg-gray-700 text-white' : 'border-gray-700 text-gray-400'}`}>
                    <input type="checkbox" checked={settings.categories.includes(cat.key)} onChange={() => toggleCategory(cat.key)}
                      className="h-4 w-4 text-nba-orange focus:ring-nba-orange border-gray-600 rounded bg-gray-700" />
                    <span className="truncate">{cat.name}{cat.inverse ? ' (neg)' : ''}</span>
                  </label>
                ))}
              </div>
              <p className="text-xs text-gray-500 mt-2">{settings.categories.length} categories; (neg): lower wins</p>
            </>
          )}
        </Section>

        <Section title="Roster">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">{fields('Roster')}</div>
          <label className={`${labelClass} mt-3`}>Starting slots by position{tag('roster.slots')}</label>
          <div className="grid grid-cols-4 sm:grid-cols-8 gap-2">
            {POSITION_SLOTS.map(s => (
              <NumberField key={s} label={s} value={slots[s]} onChange={(v) => setSlots(prev => ({ ...prev, [s]: v }))} />
            ))}
            <div>
              <label className={labelClass}>UTIL</label>
              <p className={`py-2 text-sm ${positionSlots > Number(settings.roster.active) ? 'text-red-400' : 'text-gray-300'}`}>
                {Number(settings.roster.active) - positionSlots}
              </p>
            </div>
          </div>
        </Section>

        {['Draft', 'Waivers', 'Trades', 'Playoffs', 'Guillotine'].map(section => (
          <Section key={section} title={section}>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">{fields(section)}</div>
          </Section>
        ))}

        <Section title={`Matchup schedule (${settings.schedule.length} weeks)`}>
          <div className="flex flex-wrap gap-2 mb-2">
            <button type="button" onClick={fillWeeks} className="btn-secondary text-xs">Fill weeks from NBA calendar</button>
            <button type="button" onClick={() => set('schedule', [...settings.schedule, ['', '']])} className="btn-secondary text-xs">Add week</button>
          </div>
          {settings.schedule.length === 0 ? (
            <p className="text-xs text-gray-500">No weeks yet. The optimizer needs each week's start date and opponent.</p>
          ) : (
            <div className="max-h-72 overflow-y-auto border border-gray-700 rounded">
              {settings.schedule.map(([start, opponent], i) => (
                <div key={i} className="flex items-center gap-2 px-2 py-1 border-b border-gray-700 last:border-b-0">
                  <span className="text-xs text-gray-500 w-14">Week {i + 1}</span>
                  <input type="date" value={start} onChange={(e) => setWeek(i, 0, e.target.value)} className={`${inputClass} py-1 w-40`} />
                  <input value={opponent} onChange={(e) => setWeek(i, 1, e.target.value)} list="league-team-abvs" placeholder="opponent abbreviation" className={`${inputClass} py-1 flex-1`} />
                  <button type="button" onClick={() => set('schedule', settings.schedule.filter((_, j) => j !== i))} className="text-gray-500 hover:text-red-400 px-1">&times;</button>
                </div>
              ))}
            </div>
          )}
          <datalist id="league-team-abvs">
            {teamAbbreviations.map(abv => <option key={abv} value={abv} />)}
          </datalist>
        </Section>

        <Section title="Notes">
          <textarea value={settings.notes} onChange={(e) => set('notes', e.target.value)} rows={4} className={inputClass} placeholder="Prizes, tie-breakers, anything else" />
        </Section>

        {error && <p className="text-red-400 text-sm mb-3">{error}</p>}

        <div className="flex items-center justify-between">
          <div>
            {mode === 'edit' && (
              <button type="button" onClick={remove} className="text-sm text-red-400 hover:text-red-300">Delete league</button>
            )}
          </div>
          <div className="flex gap-3">
            <button type="button" onClick={onClose} className="btn-secondary" disabled={saving}>Cancel</button>
            <button type="submit" className="btn-primary" disabled={saving}>{saving ? 'Saving...' : mode === 'edit' ? 'Save' : 'Create league'}</button>
          </div>
        </div>
      </form>
    </div>
  );
};

export default LeagueSettings;
