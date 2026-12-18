# Release guide

GitHub Releases distributes the source code, a Python wheel, and a Python source distribution. Both Python distributions include the catalog and bundled participant availability index. The wheel needs Python 3.11 or later and its declared dependencies. Researchers who want the desktop launcher, guides, and examples can use the GitHub-generated **Source code (zip)**.

## Prepare a version

1. Match the version in [`hbn_dataassistant/__init__.py`](../hbn_dataassistant/__init__.py) and [`CITATION.cff`](../CITATION.cff). Add a `## [X.Y.Z]` section to [CHANGELOG.md](../CHANGELOG.md) with the release highlights.
2. Run the [test suite](development.md) and try the [desktop](desktop.md#try-a-small-study) and [CLI](cli.md#run-a-first-study) sample workflows in a clean workspace.
3. If the bundled index or source metadata changed, follow the [archive review process](maintenance.md#ship-a-reviewed-archive). Review the files included in the release and their [notices](../NOTICE.md).
4. From a clean Git checkout, build and check the artifacts in a Python virtual environment. The distribution check uses Git to identify the tracked resources. Start with an empty `dist/` directory.

   ```sh
   python -m pip install build twine
   python -m build
   python -m twine check --strict dist/*
   python scripts/check_distribution.py
   ```

The distribution check reads the tracked resource and schema files, verifies the
compressed participant archive against its manifest, and compares each bundled
resource byte-for-byte (by SHA-256 and length) against both built artifacts.
It warns about tracked files above 50 MiB and rejects files above GitHub's
100 MiB regular Git limit. No resources are fetched, regenerated, or removed.

GitHub Releases is the distribution channel. The check reports packages above
the default PyPI upload limit without failing a GitHub release. Keep the
reviewed prebuilt knowledge available for offline installation.

## Create and review the GitHub draft

Commit the release changes and push the branch to [the GitHub repository](https://github.com/remdui/HBN-DataAssistant). Once the commit is on the default branch and its checks pass, tag that commit. For version 1.0.0, with `origin` pointing to the GitHub repository, run the following.

```sh
git tag -a v1.0.0 -m "HBN-DataAssistant 1.0.0"
git push origin v1.0.0
```

The [Draft release workflow](../.github/workflows/release.yml) runs the Windows, macOS and Linux test matrix, builds both distributions, and installs the wheel to check the catalog, bundled archive, and synthetic study. After those checks pass, it creates a GitHub draft with the changelog entry, wheel, source distribution, and `SHA256SUMS`.

Open [GitHub Releases](https://github.com/remdui/HBN-DataAssistant/releases), check the draft notes and all three assets, and choose **Publish release** when ready.
