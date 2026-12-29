import { useEffect, useState } from 'react';
import { getPlanOdds } from './services/api';

// The title chances behind this week's plan (/api/plan-odds: every team's, and what each of my swaps does): null while they are priced
// (~40 s the first time a day), {} when they can't be. `plan`: ask again when it changes; falsy = don't ask.
export default function usePlanOdds(plan, week, stat) {
  const [odds, setOdds] = useState(null);
  useEffect(() => {
    setOdds(null);
    if (!plan) return undefined;
    let timer, live = true, tries = 0;
    const ask = () => getPlanOdds(week, stat).then(o => {
      if (!live) return;
      if (o.running && ++tries < 30) timer = setTimeout(ask, 6000);
      else setOdds(o);
    }).catch(() => { if (live) setOdds({}); });
    ask();
    return () => { live = false; clearTimeout(timer); };
  }, [plan, week, stat]);
  return odds;
}
