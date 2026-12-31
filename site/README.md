# Closet Index Monitor: the website

Plain HTML, CSS and ES modules. No framework, no build step, no requests to other hosts. It reads the JSON files in
`data/v1/`, which `python -m src.publish.build` writes from the pipeline's outputs.

## Look at it

```bash
python -m http.server 8000 --directory site     # from the repository root, then open http://localhost:8000
```

Opening `index.html` as a file does not work: browsers refuse to load modules and JSON from `file://`.

## Rebuild the data

```bash
python -m src.publish.build                     # refuses to run until the release checks have passed
python -m src.publish.build --allow-unchecked   # a preview; the site says that the checks were not run
python -m src.publish.verify                    # checks the files in data/v1 without the raw data; exit code 0 or 1
```

An unchanged release gives byte-identical files, so a rebuild without new data leaves nothing to commit.

## Test it

```bash
cd site
npm ci && npm test        # unit tests, then browser tests in the installed Chrome (CHROME_PATH chooses another one)
npm run screens -- /tmp/screens      # pictures of every page: phone and desktop, light and dark
```

The packages are for testing only. Nothing in `node_modules`, `test/` or `package.json` is needed to host the site.

## Where things are

| Path | What |
|---|---|
| `index.html` | the shell: header, footer, content security policy |
| `js/main.js` | addresses (`#funds`, `#fund-uti-large-cap`, `#compare-a-vs-b`, `#method-checks`), loading and errors |
| `js/lib/calc.js`, `format.js`, `words.js` | all arithmetic, number formats and result sentences; no page code, all unit tested |
| `js/lib/dom.js` | the only place that creates elements; text is never parsed as markup |
| `js/ui/` | the portfolio bar, the other charts, the search box |
| `js/pages/` | one file per page |
| `css/site.css` | the design; the idea behind it is in the first lines |
| `fonts/` | Anek Latin by Ek Type (SIL Open Font License, `OFL.txt`), cut to the characters used here |

Sentences that contain a result are built in `words.js` from the data. Do not type a result into a page.
