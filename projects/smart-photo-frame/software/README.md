# Sindri Smart Photo Frame runtime

This project-owned application is not a Sindri module. It runs on Raspberry Pi
OS and provides the local upload API, SQLite photo index, offline slideshow and
GPIO gesture handling described by the product contract.

## Development

```bash
uv sync
uv run pytest
SDL_VIDEODRIVER=dummy uv run sindri-photo-frame --data-dir ./runtime-data --host 127.0.0.1 --port 8787
```

The service prints a new six-digit pairing code at every start. Open
`http://127.0.0.1:8787` during development, or
`http://sindri-frame.local:8787` after setting the Raspberry Pi hostname to
`sindri-frame` in Raspberry Pi Imager. Wi-Fi credentials are provisioned by the
Imager and must never be added to this repository.

## Device installation

1. Install Raspberry Pi OS Lite 64-bit with hostname `sindri-frame`, Wi-Fi and
   SSH configured in Raspberry Pi Imager.
2. Copy this directory to `/opt/sindri-photo-frame`, create the unprivileged
   `sindri-frame` system user, and create `/var/lib/sindri-photo-frame` owned by
   that user with mode `0700`.
3. Run `uv sync --extra gpio --no-dev` in `/opt/sindri-photo-frame`.
4. Install the provided service unit and polkit rule, reload systemd and enable
   the service. The polkit rule grants only the login1 power-off action required
   by a deliberate 2.5-second button hold.
5. Connect GPIO17 to the normally-open button and the other button terminal to
   ground. Keep the Waveshare touch USB disconnected.

The HTTP service binds to the LAN because this is a single-home prototype. It
does not configure port forwarding, cloud relay or public discovery. Uploaded
files are validated, hash-deduplicated and stored under
`/var/lib/sindri-photo-frame`; the 24GB limit rejects new uploads rather than
deleting existing photos.
