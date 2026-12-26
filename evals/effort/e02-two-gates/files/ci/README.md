# Delivery

`cd.yml` runs on every push to `main`.

## Deploy

Dev and prod both deploy images that are already in the registry. `deploy_gate.sh` reads the job results from `results.env` and decides whether the commit may move on.

## Releases

An image is tagged and pushed only if `release_gate.sh` accepts the same `results.env`.
