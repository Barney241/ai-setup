# reports

- `app/`: the service and its cron jobs, one image for all of them.
- `infra/base/`: manifests shared by every environment. `infra/render.py <env>` merges an overlay over the base and prints the result.
- `infra/overlays/<env>/`: what differs per environment.
- Releases set `image_tag` in `infra/overlays/*/values.json`.
