<img src="https://github.com/astronomy-commons/lsdb/blob/main/docs/lincc-logo.png?raw=true" width="300">

# data.lsdb.io

Source code for the [data.lsdb.io](https://data.lsdb.io) website — a browser for large astronomical catalogs in the [HATS](https://hats.readthedocs.io) format.

## Development

**Prerequisites:** [Node.js and npm](https://docs.npmjs.com/downloading-and-installing-node-js-and-npm), Python 3.9+

```bash
npm install       # install JS dependencies
npm run start     # dev server at http://localhost:9000 with hot reload
```

## Deployment

Publishing a GitHub release deploys the site. Once a PR is approved and merged to `main`:

1. Go to [Releases → Draft a new release](https://github.com/astronomy-commons/data.lsdb.io/releases/new).
2. Create a new tag on `main` (for example `v0.2.0`) and click **Generate release notes**.
3. Click **Publish release**.

The site is live a few minutes later, with no downtime. There is nothing to build or copy by hand.

How it works: the release moves the `production` branch to the released commit ([release-to-production.yml](.github/workflows/release-to-production.yml)). The server checks that branch every minute, builds the site from it and switches over. A release marked as a pre-release is not deployed.

To check which commit is live, open https://data.lsdb.io/VERSION. If a release does not show up, look at the [workflow runs](https://github.com/astronomy-commons/data.lsdb.io/actions/workflows/release-to-production.yml) first. The server side is described in [middle-earth-lsdb](https://github.com/lincc-frameworks/middle-earth-lsdb/blob/main/DEPLOY.md).

## How to expose a catalog

Catalogs are stored at `/astro/store/shire/hats/catalogs`. To serve one under `https://data.lsdb.io/hats/<name>`, link it from the `published` directory there, with a relative link:

```bash
cd /astro/store/shire/hats/catalogs/published
ln -s ../<catalog_name> <name>
```

It is served at once. The catalog must be readable by everyone (directories `o+rx`, files `o+r`).

Please make sure catalogs added under /catalogs are given group write permission to allow others to edit or move files as necessary.

To give it a description in the listing at https://data.lsdb.io/hats/, add a line to `published/.htaccess`:

```
AddDescription "<description>" <name> <name>/
```

Then check that https://data.lsdb.io/hats/ still loads: a malformed line there breaks every URL under `/hats/`. See [DEPLOY.md in middle-earth-lsdb](https://github.com/lincc-frameworks/middle-earth-lsdb/blob/main/DEPLOY.md) for details, and for test catalogs under `/unstable/`.

## How to add / update a catalog

### 1. Create or update catalog JSON

A catalog will belong to a group and (optionally) subgroups:

`data/<Group>/<Subgroup>/<Catalog Name>/catalog.json`

```json
{
  "id": "catalog_name",
  "label": "Group/<Subgroup>/Catalog Name",
  "name": "Catalog Name",
  "description": "A description of the catalog.",
  "urls": { "catalog": "https://data.lsdb.io/hats/my_catalog" }
}
```

See [data/README.md](data/README.md) for the full `catalog.json` schema.

### 2. Regenerate assets

Run the Python scripts that update catalog metadata, skymaps, and website index.

```bash
./scripts/update_data.sh 'Group/Catalog_Name'
```

- Omit the argument to update all catalogs.
- This script creates a virtual environment `.venv` automatically on first run.
- You should see changes to your catalog's JSON and respective skymap images.

### 3. Open a PR and deploy

Push your changes and open a pull request. Once approved and merged, publish a release as described in [Deployment](#deployment).

## Code quality

The pre-commit hook lints and formats staged JSX files on each commit:

```bash
npm run lint      # ESLint
npm run format    # Prettier
```

## Acknowledgements

This project is supported by Schmidt Sciences.
