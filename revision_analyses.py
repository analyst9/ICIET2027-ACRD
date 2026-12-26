"""Revision analyses for the ICIET 2027 camera-ready version (reviewer points 2-5).

Recomputes, offline and from the saved outputs only (no API calls):
  * Table II: outcomes by action on shared evaluation subsets
      - common subset: planner-completable worlds with an expert response, first target draw
      - joint subset: worlds of the common subset where all five outputs are legal and completed
      - non-empty subset: common-subset worlds that admit a non-empty legal declaration
  * record-level bootstrap intervals (2,000 resamples, seed 20261003) for optimal share
    and penalized regret, and the paired Defer - Retrieve difference in the non-empty subset
  * lenient re-parsing (first JSON object with a "courses" list) of all outputs
  * agreement of the two target draws and the failure-aware ordering in each draw

Usage (from code/):
    gunzip -k ../data/results.jsonl.gz
    python oracle.py oracle.json            # if not already computed
    python revision_analyses.py ../data/results.jsonl oracle.json > ../results/revision_analyses.txt
"""
import collections, json, random, sys
sys.path.insert(0, '.')
from uth_ds.coverage import coverage_cases
from uth_ds.solver import declarations
from uth_ds.experiment import evaluate

ACT = ['advise', 'clarify', 'retrieve', 'full', 'defer']
SEED, B = 20261003, 2000

rows = [json.loads(l) for l in open(sys.argv[1], encoding='utf-8')]
ORC = json.load(open(sys.argv[2]))
cases = {c['id']: c for c in coverage_cases()}

# worlds that admit a non-empty legal declaration in the restricted pool
nonempty = {}
for cid, c in cases.items():
    for w in c['worlds']:
        nonempty[(cid, w['id'])] = any(len(d) > 0 for d in declarations(w['node'], w['design']))

def ok(o): return o['completion_status'] == 'completed' and o['regret_semesters'] is not None
def legal(o): return o['feasible_true'] is True and not o['domain_errors']
def completable(r): return ORC[f"{r['case']}|{r['world']}"] is not None

common = [r for r in rows if r['expert_scheduled'] and r['outcomes']['defer']['completion_status'] != 'not_scheduled' and completable(r)]
common_ne = [r for r in common if nonempty[(r['case'], r['world'])]]
print('rows', len(rows), '| common worlds', len(common), '| non-empty worlds', len(common_ne),
      '| only-empty share of common worlds %.1f%%' % (100 * (1 - len(common_ne) / len(common))))

def record_aggregates(sub, P=2):
    agg = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0, 0.0]))
    for r in sub:
        for a in ACT:
            o = r['outcomes'][a]; c = agg[r['academic_record_id']][a]
            c[0] += 1; c[1] += ok(o) and o['regret_semesters'] == 0; c[2] += o['regret_semesters'] if ok(o) else P
    return agg

def ci(v):
    v = sorted(v); return v[int(.025 * len(v))], v[int(.975 * len(v)) - 1]

def table(sub, label):
    print('\n==', label, '==')
    joint = [r for r in sub if all(ok(r['outcomes'][a]) for a in ACT)]
    agg = record_aggregates(sub); recs = sorted(agg)
    print('worlds', len(sub), '| academic records', len(recs), '| joint legal-completed worlds', len(joint))
    random.seed(SEED); boot = collections.defaultdict(list)
    for _ in range(B):
        pick = [random.choice(recs) for _ in recs]
        tot = {a: [0, 0, 0.0] for a in ACT}
        for k in pick:
            for a in ACT:
                c = agg[k][a]; t = tot[a]; t[0] += c[0]; t[1] += c[1]; t[2] += c[2]
        est = {a: (100 * t[1] / t[0], t[2] / t[0]) for a, t in tot.items()}
        for a in ACT: boot[a].append(est[a])
        boot['defer-retrieve'].append((est['defer'][0] - est['retrieve'][0], est['defer'][1] - est['retrieve'][1]))
    for a in ACT:
        o = [r['outcomes'][a] for r in sub]; n = len(o)
        fmt = 100 * sum(not x['format']['valid'] for x in o) / n
        lg = 100 * sum(legal(x) for x in o) / n
        emp = 100 * sum(x['format']['valid'] and x['format']['courses'] == [] for x in o) / n
        reg = sum(r['outcomes'][a]['regret_semesters'] for r in joint) / len(joint) if joint else float('nan')
        opt = 100 * sum(ok(x) and x['regret_semesters'] == 0 for x in o) / n
        pens = {P: sum(x['regret_semesters'] if ok(x) else P for x in o) / n for P in (1, 2, 3)}
        lo, hi = ci([b[0] for b in boot[a]]); plo, phi = ci([b[1] for b in boot[a]])
        print(f'{a:8s} fmt {fmt:5.2f}  legal {lg:5.1f}  empty {emp:5.1f}  joint regret {reg:.3f}  '
              f'opt {opt:5.1f} [{lo:.1f}, {hi:.1f}]  pen1 {pens[1]:.3f}  pen2 {pens[2]:.3f} [{plo:.3f}, {phi:.3f}]  pen3 {pens[3]:.3f}')
    d = boot['defer-retrieve']; o_lo, o_hi = ci([x[0] for x in d]); p_lo, p_hi = ci([x[1] for x in d])
    agg_tot = {a: [sum(agg[k][a][i] for k in recs) for i in range(3)] for a in ACT}
    dopt = 100 * (agg_tot['defer'][1] / agg_tot['defer'][0] - agg_tot['retrieve'][1] / agg_tot['retrieve'][0])
    dpen = agg_tot['defer'][2] / agg_tot['defer'][0] - agg_tot['retrieve'][2] / agg_tot['retrieve'][0]
    print(f'Defer - Retrieve: opt {dopt:+.2f} pp [{o_lo:+.2f}, {o_hi:+.2f}]   pen2 {dpen:+.3f} [{p_lo:+.3f}, {p_hi:+.3f}]')

table(common, 'Common subset (Table II, first six columns)')
table(common_ne, 'Non-empty subset (Table II, last two columns)')

# lenient parsing
dec = json.JSONDecoder()
def lenient(text):
    if text is None: return None
    for i, ch in enumerate(text):
        if ch == '{':
            try: o, _ = dec.raw_decode(text[i:])
            except ValueError: continue
            if isinstance(o, dict) and isinstance(o.get('courses'), list): return json.dumps(o, ensure_ascii=False)
    return None
rec_valid = rec_legal = failed = 0
lenient_rows = []
for r in rows:
    nr = dict(r); nr['outcomes'] = dict(r['outcomes'])
    for a in ACT:
        o = r['outcomes'][a]
        if o['completion_status'] == 'not_scheduled' or o['format']['valid']: continue
        t = lenient(o['raw'])
        if a == 'defer': failed += 1
        if t is None: continue
        c = cases[r['case']]; nr['outcomes'][a] = evaluate(c, c['worlds'][r['world']], a, t, r['capacity_disclosed_auto'])
        if a == 'defer':
            rec_valid += nr['outcomes'][a]['format']['valid']; rec_legal += legal(nr['outcomes'][a])
    lenient_rows.append(nr)
print(f'\nLenient parsing: expert format failures {failed}, recovered {rec_valid}, legal {rec_legal} ({100*rec_legal/rec_valid:.1f}%)')
lmap = {(r['case'], r['world'], r['sample_id']): r for r in lenient_rows}
lc = [lmap[(r['case'], r['world'], r['sample_id'])] for r in common]
table(lc, 'Common subset, lenient parsing')
table([r for r in lc if nonempty[(r['case'], r['world'])]], 'Non-empty subset, lenient parsing')

# draw stability
print('\nDraw stability (planner-completable worlds, target actions)')
for s in (0, 1):
    sub = [r for r in rows if r['sample_id'] == s and completable(r)]
    print('draw', s + 1, {a: round(100 * sum(ok(r['outcomes'][a]) and r['outcomes'][a]['regret_semesters'] == 0 for r in sub) / len(sub), 1) for a in ACT[:4]})
by = collections.defaultdict(dict)
for r in rows: by[(r['case'], r['world'])][r['sample_id']] = r
for a in ACT[:4]:
    n = same = 0
    for d in by.values():
        if 0 in d and 1 in d:
            f0, f1 = d[0]['outcomes'][a]['format'], d[1]['outcomes'][a]['format']
            if f0['valid'] and f1['valid']: n += 1; same += sorted(f0['courses']) == sorted(f1['courses'])
    print(f'{a:8s} same declaration in both draws: {100*same/n:.1f}% of {n} worlds with two valid outputs')
