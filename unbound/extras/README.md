# Unbound extras

These files are not part of Maestro and the app does not import them.

They are the download helper that was installed into the owner's Python environment `site-packages` (not into the Maestro repo):

- `maestro_curl_download.py` patches `huggingface_hub` so each file is fetched with `curl` (plain HTTP, IPv4, resumable, retries, stall detection). If curl fails, it falls back to huggingface_hub's own plain-HTTP download with the Xet backend disabled. `MAESTRO_CURL_DOWNLOAD=0` leaves huggingface_hub unchanged. Log lines start with `[curl_download]`.
- `maestro_curl_download.pth` contains `import maestro_curl_download`. Python runs that when the `.pth` file sits in `site-packages`, which loads the helper at startup.

To use them on a machine, copy both files into that environment's `site-packages` directory. A `.pth` file only runs from `site-packages`; putting the module on `PYTHONPATH` alone does not load it.
