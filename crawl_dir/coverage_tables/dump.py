import sys,glob,pymupdf
name,pages=sys.argv[1],[int(x) for x in sys.argv[2:]]
R='/Users/dc/geha/crawl_dir/runs/coverage-policies/geha-coverage-policy-'+name
f=sorted(glob.glob(R+'/*/input/source.pdf'))[-1]
d=pymupdf.open(f)
for pn in pages:
    p=d[pn-1]
    for t in p.find_tables().tables:
        print(f'== {name} p{pn} bbox',[round(x) for x in t.bbox])
        for r in t.extract(): print('  ',[ (c or '').replace('\n','/')[:38] for c in r])
