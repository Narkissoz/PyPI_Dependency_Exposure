"""Resolve explicitly linked public advisory identifiers into connected components."""
def canonicalize(records):
    parent = {}
    scores = {}
    def find(k):
        parent.setdefault(k,k)
        while parent[k] != k:
            parent[k]=parent[parent[k]]
            k=parent[k]
        return k
    rows=list(records)
    for r in rows:
        key=(r['source'],r['id'])
        head=find(key)
        for token in [r['id'], *(r['aliases'] or [])]:
            if token:
                shared=find(('identifier',token.upper()))
                parent[shared]=find(head)
    by_component={}
    for r in rows:
        group=find((r['source'],r['id']))
        ids=by_component.setdefault(group,set())
        ids.update(x.upper() for x in [r['id'],*(r['aliases'] or [])] if x)
        if r['cvss'] is not None:
            scores[group]=max(scores.get(group,0),float(r['cvss']))
    def order(label):
        return (0 if label.startswith('CVE-') else 1 if label.startswith('GHSA-') else 2,label)
    labels={g:min(names,key=order) for g,names in by_component.items()}
    return [(r['source'],r['id'],labels[find((r['source'],r['id']))],
             scores.get(find((r['source'],r['id'])))) for r in rows]
