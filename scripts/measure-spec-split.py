import io, os, re, sys

# Разделы-журнал: читаются по надобности, а не при реализации.
JOURNAL = re.compile(
    r'(clarification|user scenarios|user story|edge case|'
    r'историч|что оставалось открытым|как закрываются вопросы|'
    r'измеримые результаты поправки|success criteria)', re.I)

root = sys.argv[1] if len(sys.argv) > 1 else 'specs'
print("%-34s %8s %8s %8s  %s" % ("фича", "всего", "голова", "журнал", "доля журнала"))
for d in sorted(os.listdir(root)):
    p = os.path.join(root, d, 'spec.md')
    if not os.path.isfile(p):
        continue
    lines = io.open(p, encoding='utf-8').read().split('\n')
    head = jour = 0
    in_journal = False
    for l in lines:
        m = re.match(r'^(#{2,3})\s+(.*)$', l)
        if m:
            lvl, title = len(m.group(1)), m.group(2)
            if lvl == 2:
                in_journal = bool(JOURNAL.search(title))
            elif JOURNAL.search(title):
                in_journal = True
        n = len(l.encode('utf-8')) + 1
        if in_journal:
            jour += n
        else:
            head += n
    tot = head + jour
    print("%-34s %8d %8d %8d  %3d%%" % (d[:34], tot, head, jour, round(100.0 * jour / tot)))
