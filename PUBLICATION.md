# Public source snapshot: plqy-studio

Prepared from the current local application source for publication to
`edgarfede08-ui/plqy-studio`. This is a fresh source snapshot; previous Git history
is not included. The original working application and its data were not changed.

Included: application code, dependency declarations, synthetic tests, user guides,
required assets, and bundled third-party code with its existing license notices.

Excluded: virtual environments, databases, business and experiment records,
credentials, backups, logs, generated notebooks/results, screenshots of real
records, machine-specific desktop shortcuts, and historical validation artifacts.
Private issuer identity defaults and matching test references have been replaced
with demonstration values. Historical workstation paths use `/home/usuario`.

Public visibility does not assign a new software license. Third-party components
retain their own licenses. No additional license is selected for original code.

## Standalone installation

Install Python 3, PyGObject, GTK 3, and WebKit2GTK using your distribution. Then:

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
./launch.sh
```

The launcher uses this checkout's `.venv` first and accepts `PLQY_PYTHON`.
The original sibling Organizador environment remains a fallback. The historical
README describes that original shared environment. Runtime `data/` is created
locally and stays ignored. Wolfram notebooks are generated on demand.

## Shell launcher permissions

After cloning a browser-uploaded copy, run `chmod +x *.sh` once before using
`./launch.sh`, `./instalar.sh`, or `./iniciar.sh`. Alternatively invoke the
launcher with `bash`. File contents are unchanged by the browser upload.
