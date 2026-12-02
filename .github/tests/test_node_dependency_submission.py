"""Execute the reusable workflow's helper without submitting dependency snapshots."""

import argparse
import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/node-dependency-submission.yml"


def helper_source():
    source = WORKFLOW.read_text()
    marker = "cat > \"$state/helper.py\" <<'SUBMISSION_PY'\n"
    assert source.count(marker) == 1
    return textwrap.dedent(
        source.split(marker, 1)[1].split("          SUBMISSION_PY", 1)[0]
    )


def helper_module():
    with tempfile.TemporaryDirectory(prefix="node-helper.") as directory:
        path = Path(directory) / "helper.py"
        path.write_text(helper_source())
        spec = importlib.util.spec_from_file_location("submission_helper", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


APP = ("app", "1.0.0")
SHARED = ("shared", "1.0.0")
PEER = ("peer", "1.0.0")
OPTIONAL = ("optional", "1.0.0")
DEV = ("dev", "1.0.0")


def store_location(identity, suffix=""):
    name, version = identity
    directory = name.replace("/", "+") + "@" + version.replace("/", "+").replace(":", "+")
    return "node_modules/.store/" + directory + suffix + "/node_modules/" + name


class SubmissionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="node-submission.")
        self.addCleanup(self.temporary.cleanup)
        self.state = Path(self.temporary.name).resolve()
        self.project = self.state / "project"
        self.project.mkdir()
        self.helper = helper_module()
        self.manifest = {
            "name": "fixture",
            "version": "1.0.0",
            "dependencies": {"app": "1.0.0"},
            "devDependencies": {"dev": "1.0.0"},
        }
        # The importer's resolved dependencies, keyed by the name the manifest uses.
        self.importer = {
            "dependencies": {"app": APP},
            "devDependencies": {"dev": DEV},
        }
        # Each installed package's resolved dependencies, by dependency field.
        self.packages = {
            APP: {
                "dependencies": {"shared": SHARED, "peer": PEER},
                "optionalDependencies": {"optional": OPTIONAL},
            },
            SHARED: {},
            PEER: {},
            OPTIONAL: {},
            DEV: {"dependencies": {"shared": SHARED}},
        }
        self.locations = {}
        self.lock = "nub.lock"
        self.lock_version = "9.0"
        self.evidence = "installed"
        self.context = {
            "sha": "a" * 40,
            "ref": "refs/heads/main",
            "workflow": "CI 🚀",
            "job": "node-dependency-submission",
            "run_id": "42",
            "repository": "org/repo",
            "working_directory": "web",
            "lockfile": "nub.lock",
        }
        self.producer = {
            "name": "syft",
            "version": "1.54.1",
            "configuration": {
                "packages": {"javascript": {"include-dev-dependencies": True}}
            },
        }

    def installed(self, identity):
        return self.locations.get(identity, [store_location(identity)])

    def production(self):
        reached, pending = set(), []
        for field in ("dependencies", "optionalDependencies"):
            pending.extend((self.importer.get(field) or {}).values())
        while pending:
            identity = pending.pop()
            if identity in reached:
                continue
            reached.add(identity)
            for values in self.packages[identity].values():
                pending.extend(values.values())
        return reached

    def lock_text(self):
        lines = [
            "lockfileVersion: '" + self.lock_version + "'",
            "",
            "settings:",
            "  autoInstallPeers: true",
            "  excludeLinksFromLockfile: false",
            "",
            "importers:",
            "",
            "  .:",
        ]
        for field in ("dependencies", "devDependencies", "optionalDependencies"):
            values = self.importer.get(field) or {}
            if values:
                lines.append("    " + field + ":")
            for key, (name, version) in sorted(values.items()):
                resolved = version if key == name else name + "@" + version
                lines += [
                    "      " + key + ":",
                    "        specifier: " + version,
                    "        version: " + resolved,
                ]
        lines += ["", "packages:", ""]
        for name, version in sorted(self.packages):
            lines += ["  '" + name + "@" + version + "':", "    resolution: {integrity: sha512-AAAA}", ""]
        lines += ["snapshots:", ""]
        for identity in sorted(self.packages):
            lines.append("  '" + identity[0] + "@" + identity[1] + "':")
            for field, values in sorted(self.packages[identity].items()):
                if values:
                    lines.append("    " + field + ":")
                for key, (_, version) in sorted(values.items()):
                    lines.append("      " + key + ": " + version)
            lines.append("")
        return "\n".join(lines) + "\n"

    def listing_tree(self, dependencies, path):
        result = {}
        for field in ("dependencies", "optionalDependencies"):
            entries = {}
            for key, identity in sorted((dependencies.get(field) or {}).items()):
                entry = {"version": identity[1]}
                if key != identity[0]:
                    entry["from"] = identity[0]
                if identity not in path:
                    entry.update(
                        self.listing_tree(self.packages[identity], path | {identity})
                    )
                entries[key] = entry
            if entries:
                result[field] = entries
        return result

    def listing(self):
        top = {"name": "fixture", "version": "1.0.0", "path": str(self.project)}
        top.update(self.listing_tree(self.importer, frozenset()))
        return [top]

    def inventory(self, members=None):
        members = self.production() if members is None else members
        return [
            {
                "name": name,
                "version": version,
                "license": "MIT",
                "path": str(self.project / location),
            }
            for name, version in sorted(members)
            for location in self.installed((name, version))
        ]

    def fixture(self):
        (self.project / "package.json").write_text(json.dumps(self.manifest))
        (self.project / self.lock).write_text(self.lock_text())
        for identity in self.packages:
            for location in self.installed(identity):
                path = self.project / location
                path.mkdir(parents=True, exist_ok=True)
                (path / "package.json").write_text(
                    json.dumps(
                        {"name": identity[0], "version": identity[1], "license": "MIT"}
                    )
                )
        for field in ("dependencies", "devDependencies", "optionalDependencies"):
            for key, identity in (self.importer.get(field) or {}).items():
                link = self.project / "node_modules" / key
                link.parent.mkdir(parents=True, exist_ok=True)
                if not link.is_symlink():
                    link.symlink_to(
                        os.path.relpath(
                            self.project / self.installed(identity)[0], link.parent
                        ),
                        target_is_directory=True,
                    )
        packages = []
        for i, identity in enumerate(sorted(self.packages)):
            name, version = identity
            if self.evidence == "installed":
                locations = [
                    {"path": "/" + location + "/package.json", "accessPath": "/" + location + "/package.json"}
                    for location in self.installed(identity)
                ]
                metadata_type = "javascript-npm-package"
            else:
                locations = [{"path": "/" + self.lock, "accessPath": "/" + self.lock}]
                metadata_type = "javascript-pnpm-lock-entry"
            packages.append(
                {
                    "id": "npm-" + str(i),
                    "name": name,
                    "version": version,
                    "type": "npm",
                    "purl": "pkg:npm/"
                    + self.helper.quote(name, safe="/")
                    + "@"
                    + self.helper.quote(version, safe=""),
                    "foundBy": "javascript-package-cataloger",
                    "language": "javascript",
                    "licenses": [],
                    "metadataType": metadata_type,
                    "metadata": {},
                    "locations": locations,
                }
            )
        packages.append(
            {
                "id": "action",
                "name": "actions/checkout",
                "version": "v7",
                "type": "github-action",
                "purl": "pkg:github/actions/checkout@v7",
                "locations": [{"path": "/.github/workflows/ci.yml"}],
                "metadata": {"untouched": ["value", 1]},
                "licenses": [],
            }
        )
        raw = {
            "artifacts": packages,
            "artifactRelationships": [],
            "files": [{"id": "file", "location": {"path": "/" + self.lock}}],
            "source": {
                "id": "source",
                "name": "fixture",
                "type": "directory",
                "version": "1.0.0",
                "metadata": {"path": str(self.project)},
            },
            "descriptor": self.producer,
            "schema": {"version": "16.1.10", "url": "https://example.com/schema"},
            "distro": {},
        }
        for package in packages:
            raw["artifactRelationships"].extend(
                [
                    {"parent": "source", "child": package["id"], "type": "contains"},
                    {"parent": package["id"], "child": "file", "type": "evident-by"},
                ]
            )
        return raw

    def normalize(self, raw, listing=None, inventory=None):
        return self.helper.normalize(
            raw,
            self.listing() if listing is None else listing,
            self.inventory() if inventory is None else inventory,
            self.project,
            self.project,
            self.lock,
        )

    def normalized(self):
        raw = self.fixture()
        return raw, self.normalize(raw)

    def converted(self):
        return {
            "version": 0,
            "detector": {
                "name": "syft",
                "version": "1.54.1",
                "url": "https://github.com/anchore/syft",
            },
            "scanned": "2026-01-01T00:00:00Z",
            "manifests": {
                str(self.project / ".github/workflows/ci.yml"): {
                    "name": "first-party",
                    "file": {
                        "source_location": str(
                            self.project / ".github/workflows/ci.yml"
                        )
                    },
                    "resolved": {
                        "action": {
                            "package_url": "pkg:github/actions/checkout@v7",
                            "scope": "runtime",
                            "relationship": "direct",
                            "dependencies": [],
                        }
                    },
                    "metadata": {"keep": "value"},
                }
            },
        }

    def test_shared_optional_graph_and_non_npm_preservation(self):
        raw, (corrected, selected, roots, edges) = self.normalized()
        self.assertEqual(set(edges), {APP, SHARED, PEER, OPTIONAL})
        self.assertEqual(roots, {APP})
        self.assertEqual(corrected["source"], raw["source"])
        self.assertEqual(corrected["files"], raw["files"])
        self.assertEqual(corrected["artifacts"][0], raw["artifacts"][-1])
        npm_edges = [
            r
            for r in corrected["artifactRelationships"]
            if r["type"] == "dependency-of"
        ]
        self.assertTrue(all(r["child"] == selected[APP]["id"] for r in npm_edges))
        self.assertEqual(len(npm_edges), 3)
        final = self.helper.snapshot(
            self.converted(), selected, roots, edges, self.project, self.context
        )
        graph = final["manifests"]["web/nub.lock"]["resolved"]
        self.assertEqual(set(graph), {"pkg:npm/" + n + "@1.0.0" for n in ("app", "shared", "peer", "optional")})
        self.assertEqual(graph["pkg:npm/app@1.0.0"]["relationship"], "direct")
        self.assertEqual(graph["pkg:npm/shared@1.0.0"]["relationship"], "indirect")
        self.assertEqual(
            graph["pkg:npm/app@1.0.0"]["dependencies"],
            sorted(selected[identity]["purl"] for identity in edges[APP]),
        )
        self.assertEqual(final["job"]["correlator"], "CI _node-dependency-submission")
        self.assertIn("web/.github/workflows/ci.yml", final["manifests"])

    def test_version_split_alias_cycles_and_git(self):
        shared2, real, git = ("shared", "2.0.0"), ("real", "2.0.0"), ("git", "github.com/org/repo/abcdef0")
        self.importer["dependencies"].update({"alias": real, "git": git})
        self.packages[APP]["dependencies"]["shared"] = shared2
        self.packages[shared2] = {"dependencies": {"app": APP}}
        self.packages[real] = {}
        self.packages[git] = {}
        raw, (corrected, selected, roots, edges) = self.normalized()
        self.assertIn(shared2, edges)
        self.assertNotIn(SHARED, edges)
        self.assertIn(APP, edges[shared2])
        self.assertEqual(selected[real]["name"], "real")
        self.assertEqual(selected[git]["version"], "github.com/org/repo/abcdef0")
        self.assertIn(real, roots)
        self.assertEqual(self.normalize(raw)[0], corrected)

    def test_peer_variants_share_one_identity(self):
        self.locations[SHARED] = [
            store_location(SHARED, "_peer@1.0.0"),
            store_location(SHARED, "_peer@2.0.0"),
        ]
        _, (_, selected, _, _) = self.normalized()
        members = self.helper.inventory_members(self.inventory(), self.project)
        self.assertEqual(members[SHARED], set(self.locations[SHARED]))
        paths = {location["path"] for location in selected[SHARED]["locations"]}
        self.assertEqual(
            paths, {"/" + location + "/package.json" for location in self.locations[SHARED]}
        )

    def test_cross_type_relationships_are_retained(self):
        self.importer["dependencies"]["shared"] = SHARED
        raw = self.fixture()
        app = next(p for p in raw["artifacts"] if p["name"] == "app")
        shared = next(p for p in raw["artifacts"] if p["name"] == "shared")
        dev = next(p for p in raw["artifacts"] if p["name"] == "dev")
        raw["artifactRelationships"].extend(
            [
                {"parent": shared["id"], "child": "action", "type": "dependency-of"},
                {"parent": "action", "child": app["id"], "type": "dependency-of"},
                {"parent": "action", "child": dev["id"], "type": "dependency-of"},
            ]
        )
        corrected, selected, roots, edges = self.normalize(raw)
        cross = [
            r
            for r in corrected["artifactRelationships"]
            if r["type"] == "dependency-of" and "action" in (r["parent"], r["child"])
        ]
        self.assertEqual(len(cross), 2)
        converted = self.converted()
        action = next(iter(converted["manifests"].values()))["resolved"]["action"]
        action["dependencies"] = ["pkg:npm/app@1.0.0", "pkg:npm/dev@1.0.0"]
        final = self.helper.snapshot(
            converted, selected, roots, edges, self.project, self.context, native=corrected
        )
        npm = final["manifests"]["web/nub.lock"]["resolved"]
        self.assertEqual(len(npm), len(selected))
        self.assertEqual(npm["pkg:npm/shared@1.0.0"]["relationship"], "direct")
        self.assertIn("action", npm["pkg:npm/app@1.0.0"]["dependencies"])
        self.assertEqual(
            final["manifests"]["web/.github/workflows/ci.yml"]["resolved"]["action"][
                "dependencies"
            ],
            ["pkg:npm/shared@1.0.0"],
        )
        self.assertNotIn("pkg:npm/dev@1.0.0", npm)

    def test_native_member_is_validated_as_an_installed_record(self):
        self.fixture()
        (self.project / store_location(APP) / "package.json").write_text(
            '{"name":"wrong","version":"1.0.0"}'
        )
        with self.assertRaisesRegex(ValueError, "installed name"):
            self.helper.inventory_members(self.inventory(), self.project)

    def test_npm_purl_identity_and_qualifiers_are_validated(self):
        raw = self.fixture()
        app = next(p for p in raw["artifacts"] if p["name"] == "app")
        for value in (
            "pkg:npm/other@1.0.0",
            "pkg:npm/app@9.0.0",
            "pkg:npm/app@1.0.0?source=x&source=y",
            "pkg:npm/app@1.0.0?source=%ZZ",
            "pkg:npm/app@1.0.0?source=line%0Abreak",
            "pkg:npm/app@1.0.0#../file",
        ):
            app["purl"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.normalize(raw)
        app["purl"] = "pkg:npm/app@1.0.0?vcs_url=https%3A%2F%2Fexample.com%2Frepo"
        _, selected, roots, edges = self.normalize(raw)
        final = self.helper.snapshot(
            self.converted(), selected, roots, edges, self.project, self.context
        )
        self.assertEqual(
            final["manifests"]["web/nub.lock"]["resolved"]["pkg:npm/app@1.0.0"][
                "package_url"
            ],
            app["purl"],
        )
        conflict = copy.deepcopy(app)
        conflict["id"] = "conflicting-source"
        conflict["purl"] = (
            "pkg:npm/app@1.0.0?vcs_url=https%3A%2F%2Fother.example%2Frepo"
        )
        raw["artifacts"].append(conflict)
        with self.assertRaisesRegex(ValueError, "conflicting npm PURLs"):
            self.normalize(raw)

    def test_pnpm_lock_evidence_and_manifest_key(self):
        self.lock = self.context["lockfile"] = "pnpm-lock.yaml"
        self.evidence = "lock"
        _, (corrected, selected, roots, edges) = self.normalized()
        self.assertEqual(set(selected), {APP, SHARED, PEER, OPTIONAL})
        installed = {location["path"] for location in selected[APP]["locations"]}
        self.assertEqual(
            installed, {"/pnpm-lock.yaml", "/" + store_location(APP) + "/package.json"}
        )
        final = self.helper.snapshot(
            self.converted(), selected, roots, edges, self.project, self.context
        )
        self.assertIn("web/pnpm-lock.yaml", final["manifests"])
        self.assertNotIn("web/nub.lock", final["manifests"])

    def test_lockfile_selection(self):
        self.fixture()
        self.assertEqual(self.helper.lockfile(self.project), "nub.lock")
        (self.project / "pnpm-lock.yaml").write_text(self.lock_text())
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.helper.lockfile(self.project)
        (self.project / "pnpm-lock.yaml").unlink()
        for name in self.helper.FOREIGN_LOCKS:
            (self.project / name).write_text("{}")
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "another package manager"):
                self.helper.lockfile(self.project)
            (self.project / name).unlink()
        (self.project / "nub.lock").unlink()
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.helper.lockfile(self.project)

    def test_lock_version_workspaces_and_local_resolutions(self):
        self.fixture()
        path = self.project / self.lock
        self.helper.check_lock(path)
        for value in ("9.1",):
            self.lock_version = value
            path.write_text(self.lock_text())
            self.helper.check_lock(path)
        for value in ("6.0", "5.4", "10.0", "9"):
            self.lock_version = value
            path.write_text(self.lock_text())
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "unsupported lockfile"):
                self.helper.check_lock(path)
        self.lock_version = "9.0"
        path.write_text(self.lock_text().replace("lockfileVersion: '9.0'\n", ""))
        with self.assertRaisesRegex(ValueError, "unsupported lockfile"):
            self.helper.check_lock(path)
        path.write_text(
            self.lock_text().replace("importers:\n\n  .:\n", "importers:\n\n  .:\n\n  packages/a:\n")
        )
        with self.assertRaisesRegex(ValueError, "workspace"):
            self.helper.check_lock(path)
        for local in (
            "        version: link:../local\n",
            "        version: file:../local\n",
            "  local@file:../local:\n",
            "    resolution: {directory: ../local, type: directory}\n",
        ):
            path.write_text(self.lock_text() + local)
            with self.subTest(local=local), self.assertRaisesRegex(ValueError, "local package"):
                self.helper.check_lock(path)
        listing = self.listing()
        listing[0]["dependencies"]["app"]["version"] = "link:../local"
        with self.assertRaisesRegex(ValueError, "local package"):
            self.helper.graph(listing, self.project)

    def test_listing_must_describe_this_production_project(self):
        self.fixture()
        for listing in ([], {}, self.listing() * 2, [None]):
            with self.subTest(listing=listing), self.assertRaisesRegex(ValueError, "exactly one"):
                self.helper.graph(listing, self.project)
        listing = self.listing()
        listing[0]["path"] = str(self.state)
        with self.assertRaisesRegex(ValueError, "another project"):
            self.helper.graph(listing, self.project)
        listing = self.listing()
        listing[0]["devDependencies"] = {"dev": {"version": "1.0.0"}}
        with self.assertRaisesRegex(ValueError, "devDependencies"):
            self.helper.graph(listing, self.project)
        listing = self.listing()
        listing[0]["dependencies"]["app"]["from"] = "bad name"
        with self.assertRaisesRegex(ValueError, "package name"):
            self.helper.graph(listing, self.project)

    def test_retained_npm_references_are_not_pruned(self):
        _, (_, selected, roots, edges) = self.normalized()
        converted = self.converted()
        action = next(iter(converted["manifests"].values()))["resolved"]["action"]
        action["dependencies"] = ["pkg:npm/shared@1.0.0", "pkg:npm/dev@1.0.0"]
        final = self.helper.snapshot(
            converted, selected, roots, edges, self.project, self.context
        )
        self.assertEqual(
            final["manifests"]["web/.github/workflows/ci.yml"]["resolved"]["action"][
                "dependencies"
            ],
            ["pkg:npm/shared@1.0.0"],
        )

    def test_empty_production_is_valid(self):
        self.manifest["dependencies"] = {}
        self.importer["dependencies"] = {}
        raw, (corrected, selected, roots, edges) = self.normalized()
        self.assertEqual(selected, {})
        self.assertEqual(edges, {})
        self.assertEqual(corrected["artifacts"], [raw["artifacts"][-1]])
        self.assertEqual(
            self.helper.snapshot(
                self.converted(), selected, roots, edges, self.project, self.context
            )["manifests"]["web/nub.lock"]["resolved"],
            {},
        )

    def test_missing_converted_manifests_requires_empty_native(self):
        _, (corrected, selected, roots, edges) = self.normalized()
        converted = self.converted()
        converted.pop("manifests")
        with self.assertRaisesRegex(ValueError, "omitted nonempty"):
            self.helper.snapshot(
                converted, selected, roots, edges, self.project, self.context, native=corrected
            )
        empty = {"artifacts": [], "artifactRelationships": []}
        final = self.helper.snapshot(
            converted, {}, set(), {}, self.project, self.context, native=empty
        )
        self.assertEqual(set(final["manifests"]), {"web/nub.lock"})
        self.assertEqual(final["manifests"]["web/nub.lock"]["resolved"], {})
        converted["manifests"] = None
        with self.assertRaisesRegex(ValueError, "invalid converted manifests"):
            self.helper.snapshot(
                converted, {}, set(), {}, self.project, self.context, native=empty
            )
        self.context["lockfile"] = "package-lock.json"
        with self.assertRaisesRegex(ValueError, "unsupported lockfile"):
            self.helper.snapshot(self.converted(), {}, set(), {}, self.project, self.context)

    def test_git_directory_links_are_validated_before_pruning(self):
        self.fixture()
        outside = self.state / "outside"
        outside.mkdir()
        for parent in (self.project, self.project / store_location(APP)):
            git = parent / ".git"
            git.mkdir()
            self.helper.check_tree(self.project)
            git.rmdir()
            git.symlink_to(outside, target_is_directory=True)
            with (
                self.subTest(parent=parent),
                self.assertRaisesRegex(ValueError, "escapes"),
            ):
                self.helper.check_tree(self.project)
            git.unlink()
            git.symlink_to(outside / "missing", target_is_directory=True)
            with self.subTest(parent=parent), self.assertRaises(FileNotFoundError):
                self.helper.check_tree(self.project)
            git.unlink()

    def test_proto_is_data_and_controls_are_rejected(self):
        proto = ("__proto__", "1.0.0")
        self.importer["dependencies"]["__proto__"] = proto
        self.packages[proto] = {}
        _, (_, selected, _, _) = self.normalized()
        self.assertIn(proto, selected)
        for value in ("a\nb", "a\x00b", "a\rb", "a\x7fb", "a\x85b"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.helper.text(value)

    def test_missing_malformed_native_inventory_fails(self):
        raw = self.fixture()
        for value in (
            {},
            [None],
            [{"name": "app", "version": "1.0.0"}],
            [],
            self.inventory()[1:],
        ):
            with (
                self.subTest(value=value),
                self.assertRaises((ValueError, KeyError, TypeError)),
            ):
                self.normalize(raw, inventory=value)
        (self.project / store_location(SHARED) / "package.json").unlink()
        with self.assertRaises(FileNotFoundError):
            self.normalize(raw)

    def test_native_versions_and_path_mismatch_fail(self):
        raw = self.fixture()
        value = self.inventory()
        value[0]["version"] = "9.0.0"
        with self.assertRaisesRegex(ValueError, "installed version"):
            self.normalize(raw, inventory=value)
        value = self.inventory()
        value[0]["path"] = str(self.state)
        with self.assertRaisesRegex(ValueError, "escapes"):
            self.normalize(raw, inventory=value)
        value = self.inventory()
        value[0]["path"] = "node_modules/app"
        with self.assertRaisesRegex(ValueError, "absolute"):
            self.normalize(raw, inventory=value)
        value = self.inventory()
        value.append(copy.deepcopy(value[0]))
        with self.assertRaisesRegex(ValueError, "duplicate native path"):
            self.normalize(raw, inventory=value)
        (self.project / "elsewhere").mkdir()
        (self.project / "elsewhere/package.json").write_text('{"name":"app","version":"1.0.0"}')
        value = self.inventory()
        value[0]["path"] = str(self.project / "elsewhere")
        with self.assertRaisesRegex(ValueError, "not an installation"):
            self.normalize(raw, inventory=value)

    def test_listing_and_inventory_must_agree(self):
        raw = self.fixture()
        listing = self.listing()
        del listing[0]["dependencies"]["app"]["optionalDependencies"]
        with self.assertRaisesRegex(ValueError, "differs from dependency listing"):
            self.normalize(raw, listing=listing)
        with self.assertRaisesRegex(ValueError, "differs from dependency listing"):
            self.normalize(raw, inventory=self.inventory(self.production() | {DEV}))

    def test_missing_syft_and_invalid_references_fail(self):
        raw = self.fixture()
        raw["artifactRelationships"].append(
            {"parent": "file", "child": "missing", "type": "contains"}
        )
        with self.assertRaisesRegex(ValueError, "dangling"):
            self.normalize(raw)
        raw["artifactRelationships"].pop()
        raw["descriptor"]["configuration"]["packages"]["javascript"][
            "include-dev-dependencies"
        ] = False
        with self.assertRaisesRegex(ValueError, "disabled"):
            self.normalize(raw)

    def test_root_evidence_cannot_be_replaced_by_nested_project(self):
        for location in ("/fixture/nub.lock", "/fixture/node_modules/app/package.json"):
            raw = self.fixture()
            app = next(p for p in raw["artifacts"] if p["name"] == "app")
            app["locations"] = [{"path": location}]
            with self.subTest(location=location), self.assertRaisesRegex(ValueError, "root Syft evidence"):
                self.normalize(raw)

    def test_relative_source_prefix_is_applied_once(self):
        converted = self.converted()
        manifest = next(iter(converted["manifests"].values()))
        for prefix in (".", "web"):
            source_location = (
                ".github/workflows/ci.yml"
                if prefix == "."
                else "web/.github/workflows/ci.yml"
            )
            manifest["file"]["source_location"] = source_location
            final = self.helper.snapshot(
                converted, {}, set(), {}, self.project, self.context, prefix
            )
            self.assertIn("web/.github/workflows/ci.yml", final["manifests"])
            self.assertNotIn("web/web/.github/workflows/ci.yml", final["manifests"])

    def test_paths_containment_and_internal_links(self):
        self.fixture()
        for value in ("", "/absolute", "../outside", "a/../../b", "a\nb", "a\\b"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.helper.prepare(self.project, value)
        link = self.project / "external"
        link.symlink_to(self.state)
        with self.assertRaisesRegex(ValueError, "escapes"):
            self.helper.prepare(self.project, ".")
        link.unlink()
        link.symlink_to(self.project / "package.json")
        self.assertEqual(self.helper.prepare(self.project, "."), self.project)
        link.unlink()
        link.symlink_to(self.project / "missing")
        with self.assertRaises(FileNotFoundError):
            self.helper.prepare(self.project, ".")
        link.unlink()
        (self.project / self.lock).unlink()
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.helper.prepare(self.project, ".")

    def test_snapshot_trigger_allowlist(self):
        allowed = ("push", "schedule", "workflow_dispatch")
        self.assertEqual(self.helper.SNAPSHOT_EVENTS, set(allowed))
        for event in allowed:
            self.assertEqual(self.helper.snapshot_sha(event, "a" * 40), "a" * 40)
        for event in (
            "pull_request",
            "pull_request_review",
            "pull_request_review_comment",
            "pull_request_target",
            "issue_comment",
            "workflow_run",
            "merge_group",
            "",
        ):
            with (
                self.subTest(event=event),
                self.assertRaisesRegex(ValueError, "unsupported trigger"),
            ):
                self.helper.snapshot_sha(event, "a" * 40)
        for sha in ("not-a-sha", "A" * 40, "a" * 39, None):
            with self.subTest(sha=sha), self.assertRaisesRegex(ValueError, "SHA"):
                self.helper.snapshot_sha("push", sha)

    def test_guard_refuses_pull_request_runs_before_checkout(self):
        source = WORKFLOW.read_text()
        guard = "python3 -I \"$state/helper.py\" guard\n"
        checkout = source.split("      - name: Checkout snapshot commit\n")
        self.assertEqual(len(checkout), 2)
        self.assertIn(guard, checkout[0])
        step = checkout[1].split("      - name:")[0]
        self.assertNotIn("ref:", step)
        self.assertNotIn("repository:", step)
        self.assertNotIn("steps.", step)
        helper = self.state / "helper.py"
        helper.write_text(helper_source())

        def run_guard(event):
            return subprocess.run(
                [sys.executable, "-I", "-B", str(helper), "guard"],
                env={"EVENT_NAME": event, "CONTEXT_SHA": "a" * 40},
                capture_output=True,
                timeout=10,
                check=False,
            )

        self.assertEqual(run_guard("push").returncode, 0)
        refused = run_guard("pull_request")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(b"unsupported trigger 'pull_request'", refused.stderr)

    def test_tool_install_stays_in_run_owned_state(self):
        source = WORKFLOW.read_text()
        self.assertNotIn("setup-bun", source)
        install = source.split("      - name: Install nub\n")[1].split("      - name:")[0]
        for line in (
            "MISE_CEILING_PATHS: ${{ steps.state.outputs.root }}/mise\n",
            "cache: false\n",
            "env: false\n",
            "export_path: false\n",
            "add_shims_to_path: false\n",
        ):
            self.assertIn(line, install)
        build = source.split("      - name: Build and validate production submission\n")[1]
        self.assertIn('"${STATE}/mise/data/installs/"*', build.split("      - name:")[0])

    def test_json_duplicates_and_unsafe_metadata(self):
        path = self.state / "input.json"
        path.write_text('{"__proto__":1,"__proto__":2}')
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.helper.load(path)
        path.write_text('{"value": NaN}')
        with self.assertRaisesRegex(ValueError, "non-finite"):
            self.helper.load(path)
        final = self.converted()
        next(iter(final["manifests"].values()))["file"]["source_location"] = (
            "/outside/file"
        )
        with self.assertRaisesRegex(ValueError, "escapes"):
            self.helper.snapshot(final, {}, set(), {}, self.project, self.context)

    def test_atomic_write_failure_and_stale_output(self):
        path = self.state / "output.json"
        with (
            patch.object(
                self.helper.os, "replace", side_effect=OSError("publication failed")
            ),
            self.assertRaises(OSError),
        ):
            self.helper.atomic(path, {"data": 1})
        self.assertFalse(path.exists())
        self.assertFalse(list(self.state.glob(".pending-*")))
        self.helper.atomic(path, {"data": 1})
        with self.assertRaisesRegex(ValueError, "stale"):
            self.helper.atomic(path, {"data": 2})

    def patch_fixture(self, field="pnpm"):
        name = "patches/@scope%2Fapp@github%3Aorg%2Frepo#abcdef0.patch"
        if field == "pnpm":
            self.manifest["pnpm"] = {"patchedDependencies": {"app@1.0.0": name}}
        else:
            self.manifest["patchedDependencies"] = {"app@1.0.0": name}
        self.fixture()
        shutil.rmtree(self.project / "node_modules")
        path = self.project / name
        path.parent.mkdir()
        path.write_text(
            "diff --git a/index.js b/index.js\n--- a/index.js\n+++ b/index.js\n@@ -1 +1 @@\n-old\n+new\n"
        )
        return name

    def run_with_install_stub(self, state, install):
        argv = [
            "helper.py",
            "run",
            "--state",
            str(state),
            "--workspace",
            str(self.project),
            "--wd",
            ".",
            "--sha",
            self.context["sha"],
            "--nub",
            "fixture-nub",
            "--syft",
            "fixture-syft",
        ]
        environment = {
            "REPOSITORY": "org/repo",
            "WORKFLOW": "CI",
            "JOB": "node-dependency-submission",
            "RUN_ID": "42",
            "REF": "refs/heads/main",
            "GITHUB_OUTPUT": str(state / "outputs"),
        }
        commands = []

        def execute(command, run_state, cwd, output=None):
            commands.append(command)
            if command[0] == "/usr/bin/git":
                return (self.context["sha"] + "\n").encode()
            if command[0] == "fixture-nub" and command[1] == "install":
                for flag in ("--frozen-lockfile", "--ignore-scripts", "--ignore-pnpmfile"):
                    self.assertIn(flag, command)
                install(cwd)
                return b""
            if command[0] == "fixture-nub":
                self.assertEqual(Path(cwd), state / "project")
                return b"[]"
            if output is not None:
                output.write_text("{}")
            return b"{}"

        with (
            patch.object(sys, "argv", argv),
            patch.dict(os.environ, environment),
            patch.object(self.helper, "execute", side_effect=execute),
            patch.object(
                self.helper, "finish", return_value="fixture.spdx.json"
            ) as finish,
        ):
            self.helper.main()
            finish.assert_called_once()
            args = finish.call_args.args[0]
            self.assertEqual(Path(args.listing), state / "listing.json")
            self.assertEqual(self.helper.load(state / "context.json")["lockfile"], self.lock)
        return commands

    def test_actual_run_stages_patch_inputs_before_install(self):
        for field in ("pnpm", "top"):
            with self.subTest(field=field):
                shutil.rmtree(self.project)
                self.project.mkdir()
                self.manifest.pop("pnpm", None)
                self.manifest.pop("patchedDependencies", None)
                name = self.patch_fixture(field)
                state = self.state / ("run-" + field)
                state.mkdir(mode=0o700)
                expected = self.helper.input_hashes(
                    self.project, ["package.json", self.lock, name]
                )
                for config in (".npmrc", "nub.jsonc", "pnpm-workspace.yaml", ".pnpmfile.cjs"):
                    (self.project / config).write_text("consumer configuration\n")

                def install(project):
                    self.assertEqual(self.helper.input_hashes(project, expected), expected)
                    for config in (".npmrc", "nub.jsonc", "pnpm-workspace.yaml", ".pnpmfile.cjs"):
                        self.assertFalse((project / config).exists())
                    self.assertEqual(
                        (project / name).read_bytes(), (self.project / name).read_bytes()
                    )

                commands = self.run_with_install_stub(state, install)
                self.assertEqual(self.helper.input_hashes(self.project, expected), expected)
                self.assertIn(
                    ["fixture-nub", "list", "--prod", "--json", "--depth", "Infinity"], commands
                )
                self.assertIn(
                    ["fixture-nub", "licenses", "--prod", "--json", "--long"], commands
                )

    def test_actual_run_refuses_workspace_lock_before_install(self):
        self.fixture()
        shutil.rmtree(self.project / "node_modules")
        lock = self.project / self.lock
        lock.write_text(lock.read_text().replace("  .:\n", "  .:\n\n  packages/a:\n", 1))
        state = self.state / "run"
        state.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "workspace"):
            self.run_with_install_stub(state, lambda _: self.fail("install ran"))

    def test_actual_run_rejects_changed_manifest_lock_or_patch(self):
        name = self.patch_fixture()
        for index, target in enumerate(("package.json", self.lock, name)):
            state = self.state / ("run-" + str(index))
            state.mkdir(mode=0o700)

            def install(project, target=target):
                path = project / target
                path.write_bytes(path.read_bytes() + b"\n")

            with (
                self.subTest(target=target),
                self.assertRaisesRegex(ValueError, "installation inputs changed"),
            ):
                self.run_with_install_stub(state, install)

    def test_actual_run_rejects_unsafe_or_missing_patch_inputs(self):
        self.patch_fixture()
        for index, value in enumerate(
            (
                "../escape.patch",
                "/escape.patch",
                "patches/a\nb.patch",
                ".npmrc",
                "pnpm-workspace.yaml",
                "nub.lock",
                "node_modules/a/package.json",
                "patches",
                "patches/missing.patch",
                ["patches/a.patch"],
            )
        ):
            self.manifest["pnpm"] = {"patchedDependencies": {"app@1.0.0": value}}
            self.fixture()
            shutil.rmtree(self.project / "node_modules")
            state = self.state / ("unsafe-" + str(index))
            state.mkdir(mode=0o700)

            def install(_):
                self.fail("unsafe patch reached nub installation")

            with (
                self.subTest(value=value),
                self.assertRaises((ValueError, FileNotFoundError)),
            ):
                self.run_with_install_stub(state, install)
        outside = self.state / "outside.patch"
        outside.write_text("outside")
        link = self.project / "patches/escape.patch"
        link.symlink_to(outside)
        self.manifest["pnpm"] = {"patchedDependencies": {"app@1.0.0": "patches/escape.patch"}}
        self.fixture()
        shutil.rmtree(self.project / "node_modules")
        state = self.state / "symlink"
        state.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "escapes"):
            self.run_with_install_stub(state, install)

    def test_environment_is_allowlisted(self):
        with patch.dict(
            os.environ,
            {
                "NODE_OPTIONS": "--require=evil",
                "npm_config_registry": "https://evil.example",
                "NPM_CONFIG_USERCONFIG": "evil",
                "SYFT_CONFIG": "evil",
                "GITHUB_TOKEN": "secret",
            },
        ):
            environment = self.helper.safe_env(self.state)
        for name in ("NODE_OPTIONS", "npm_config_registry", "NPM_CONFIG_USERCONFIG", "SYFT_CONFIG", "GITHUB_TOKEN"):
            self.assertNotIn(name, environment)
        self.assertEqual(environment["npm_config_store_dir"], str(self.state / "store"))
        self.assertEqual(environment["npm_config_enable_global_virtual_store"], "false")
        self.assertEqual(environment["npm_config_ignore_scripts"], "true")
        for name in ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "TMPDIR"):
            self.assertTrue(Path(environment[name]).is_relative_to(self.state))

    def test_warning_failure_and_exact_conversion_notice(self):
        for command, stdout, stderr, code in (
            (["nub", "list"], b"[]", b"", 1),
            (["nub", "list"], b"[]", b"note\n", 0),
            (["nub", "licenses"], b"[]", b"WARN x\n", 0),
            (["nub", "install"], b"", b"WARN store fallback code=WARN_NUB_STORE_FALLBACK\n", 0),
            (["nub", "install"], b"", b"  ERR_AUBE_PATCH_FAILED\n", 0),
            (["nub", "install"], b"", b" x code=ERR_NUB_X\n", 0),
            (["syft", "scan"], b"{}", b"error: skipped", 0),
        ):
            with (
                self.subTest(command=command, stderr=stderr),
                patch.object(
                    self.helper.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], code, stdout, stderr),
                ),
                self.assertRaises(ValueError),
            ):
                self.helper.execute(command, self.state, self.project)
        report = b"dependencies:\n+ is-error 2.2.2\n+ http-errors 2.0.0\n\nnub 0.11.3 \xc2\xb7 installed 2 packages\n"
        with patch.object(
            self.helper.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, b"", report),
        ):
            self.assertEqual(self.helper.execute(["nub", "install"], self.state, self.project), b"")
        notice = b"[0000]  WARN convert is an experimental feature, run `syft convert -h` for help\n"
        with patch.object(
            self.helper.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, b"{}", notice),
        ):
            self.assertEqual(
                self.helper.execute(["syft", "convert"], self.state, self.project),
                b"{}",
            )
        with (
            patch.object(
                self.helper.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(
                    [], 0, b"{}", notice + b"warning: incomplete\n"
                ),
            ),
            self.assertRaises(ValueError),
        ):
            self.helper.execute(["syft", "convert"], self.state, self.project)

    def test_syft_config_adds_installed_package_cataloger(self):
        self.helper.configs(self.state)
        config = (self.state / "syft.yaml").read_text()
        self.assertIn('select-catalogers:\n  - "+javascript-package-cataloger"\n', config)
        self.assertIn("include-dev-dependencies: true", config)

    def test_cleanup_partial_initialization_read_only_and_symlink(self):
        code = textwrap.dedent(
            WORKFLOW.read_text()
            .split("python3 -I - <<'CLEANUP_PY'\n")[1]
            .split("          CLEANUP_PY")[0]
        )
        target = Path(tempfile.mkdtemp(prefix="node-submission.", dir=self.state))
        (target / "partial").write_text("partial")
        locked = target / "mise/data/installs/nub"
        locked.mkdir(parents=True)
        (locked / "nub").write_text("binary")
        locked.chmod(0o500)

        def run_cleanup():
            return subprocess.run(
                [sys.executable, "-I", "-B", "-c", code],
                env={"STATE": str(target), "RUNNER_TEMP": str(self.state)},
                capture_output=True,
                timeout=10,
                check=False,
            )

        completed = run_cleanup()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertFalse(target.exists())
        target.symlink_to(self.project)
        self.assertNotEqual(run_cleanup().returncode, 0)
        self.assertTrue(self.project.exists())

    @unittest.skipUnless(shutil.which("node"), "Node is required for publisher checks")
    def test_actual_publisher_rejects_tampering_and_api_failure(self):
        step = (
            WORKFLOW.read_text()
            .split("      - name: Submit validated snapshot\n")[1]
            .split("      - name:")[0]
        )
        code = textwrap.dedent(step.split("          script: |\n")[1])
        publication = self.state / "published"
        publication.mkdir()
        snapshot = publication / "snapshot.json"
        snapshot.write_text(json.dumps({"sha": "a" * 40}))
        receipt = {
            "sha": "a" * 40,
            "sha256": self.helper.hashlib.sha256(snapshot.read_bytes()).hexdigest(),
        }
        (publication / "receipt.json").write_text(json.dumps(receipt))
        wrapper = """
        const AsyncFunction = Object.getPrototypeOf(async function(){}).constructor;
        const github = {request: async (route, body) => {
          if (route !== 'POST /repos/{owner}/{repo}/dependency-graph/snapshots' ||
              body.owner !== 'org' || body.repo !== 'repo') throw new Error('wrong request');
          if (process.env.REJECT === '1') throw new Error('request rejected');
          return JSON.parse(process.env.RESPONSE);
        }};
        const context = {repo: {owner: 'org', repo: 'repo'}};
        new AsyncFunction('require', 'github', 'context', process.env.CODE)(require, github, context)
          .catch(error => { console.error(error.message); process.exitCode = 1; });
        """

        def run_publisher(response, *, reject=False):
            return subprocess.run(
                [shutil.which("node"), "-e", wrapper],
                env={
                    "STATE": str(self.state),
                    "SNAPSHOT_SHA": "a" * 40,
                    "CODE": code,
                    "RESPONSE": json.dumps(response),
                    "REJECT": "1" if reject else "0",
                },
                capture_output=True,
                timeout=10,
                check=False,
            )

        valid = {"status": 201, "data": {"result": "SUCCESS"}}
        cases = [
            (valid, True),
            ({"status": 201, "data": {"result": "ACCEPTED"}}, True),
            (
                {
                    "status": 201,
                    "data": {
                        "result": "INVALID",
                        "message": "invalid snapshot fixture",
                    },
                },
                False,
            ),
            ({"status": 201, "data": {"result": "UNEXPECTED"}}, False),
            ({"status": 201, "data": {"result": None}}, False),
            ({"status": 201, "data": {"result": 1}}, False),
            ({"status": 201, "data": {}}, False),
            ({"status": 201}, False),
            ({"status": 201, "data": None}, False),
            ({"status": 500, "data": {"result": "SUCCESS"}}, False),
            ({"status": 202, "data": {"result": "ACCEPTED"}}, False),
        ]
        for response, accepted in cases:
            with self.subTest(response=response):
                completed = run_publisher(response)
                self.assertEqual(completed.returncode == 0, accepted)
                if (response.get("data") or {}).get("result") == "INVALID":
                    self.assertIn(b"INVALID", completed.stderr)
                    self.assertIn(b"invalid snapshot fixture", completed.stderr)
        completed = run_publisher(valid, reject=True)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn(b"request rejected", completed.stderr)
        snapshot.write_text(json.dumps({"sha": "b" * 40}))
        completed = run_publisher(valid)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn(b"snapshot publication validation failed", completed.stderr)

    @unittest.skipUnless(shutil.which("nub"), "nub is required for non-execution checks")
    def test_native_install_inventory_do_not_execute_scripts_or_pnpmfile(self):
        nub = shutil.which("nub")
        local = self.state / "local"
        local.mkdir()
        (local / "package.json").write_text(
            json.dumps(
                {
                    "name": "local",
                    "version": "1.0.0",
                    "scripts": {"install": "touch dependency-sentinel"},
                }
            )
        )
        evil = self.state / "preload.js"
        sentinel = self.state / "preload-sentinel"
        evil.write_text(
            f"require('fs').writeFileSync({json.dumps(str(sentinel))}, 'ran');"
        )
        manifest = {
            "name": "fixture",
            "version": "1.0.0",
            "scripts": {"preinstall": "touch lifecycle-sentinel"},
            "dependencies": {"local": "file:../local"},
        }
        (self.project / "package.json").write_text(json.dumps(manifest))
        (self.project / ".pnpmfile.cjs").write_text(
            "require('fs').writeFileSync('pnpmfile-sentinel', 'ran');\n"
            "module.exports = {hooks: {}};\n"
        )
        self.helper.configs(self.state)
        with patch.dict(os.environ, {"NODE_OPTIONS": "--require=" + str(evil)}):
            self.helper.execute(
                [nub, "install", "--ignore-scripts", "--ignore-pnpmfile"],
                self.state,
                self.project,
            )
            self.helper.execute(
                [nub, "install", "--frozen-lockfile", "--ignore-scripts", "--ignore-pnpmfile"],
                self.state,
                self.project,
            )
            output = self.helper.execute(
                [nub, "licenses", "--prod", "--json", "--long"], self.state, self.project
            )
        self.assertIsInstance(json.loads(output), list)
        self.assertTrue((self.state / "store").is_dir())
        self.assertFalse(sentinel.exists())
        self.assertFalse((self.project / "lifecycle-sentinel").exists())
        self.assertFalse((self.project / "pnpmfile-sentinel").exists())
        self.assertFalse((local / "dependency-sentinel").exists())

    def assert_empty_actual_conversion(self, dev_only):
        nub = shutil.which("nub")
        self.manifest = {"name": "fixture", "version": "1.0.0", "dependencies": {}}
        self.importer = {}
        self.packages = {}
        if dev_only:
            self.manifest["devDependencies"] = {"dev": "1.0.0"}
            self.importer = {"devDependencies": {"dev": DEV}}
            self.packages = {DEV: {}}
        self.fixture()
        self.helper.configs(self.state)
        listing = self.helper.execute(
            [nub, "list", "--prod", "--json", "--depth", "Infinity"], self.state, self.project
        )
        inventory = self.helper.execute(
            [nub, "licenses", "--prod", "--json", "--long"], self.state, self.project
        )
        self.assertEqual(json.loads(inventory), [])
        syft = os.environ["SUBMISSION_TEST_SYFT"]
        raw = self.helper.execute(
            [
                syft,
                "scan",
                "dir:" + str(self.project),
                "--config",
                str(self.state / "syft.yaml"),
                "--source-name",
                "fixture",
                "--source-version",
                self.context["sha"],
                "--exclude",
                self.helper.EXCLUDE,
                "-o",
                "syft-json",
            ],
            self.state,
            self.state,
        )
        (self.state / "raw.json").write_bytes(raw)
        (self.state / "listing.json").write_bytes(listing)
        (self.state / "inventory.json").write_bytes(inventory)
        (self.state / "inventory.stderr").write_bytes(b"")
        (self.state / "context.json").write_text(json.dumps(self.context))
        args = argparse.Namespace(
            state=str(self.state),
            project=str(self.project),
            source=str(self.project),
            syft=syft,
            raw=str(self.state / "raw.json"),
            listing=str(self.state / "listing.json"),
            inventory=str(self.state / "inventory.json"),
            inventory_stderr=str(self.state / "inventory.stderr"),
            context=str(self.state / "context.json"),
        )
        self.helper.finish(args)
        final = self.helper.load(self.state / "published/snapshot.json")
        self.assertEqual(final["manifests"]["web/nub.lock"]["resolved"], {})

    @unittest.skipUnless(
        shutil.which("nub") and os.environ.get("SUBMISSION_TEST_SYFT"),
        "nub and released Syft are required for empty-inventory conversion",
    )
    def test_actual_dev_only_inventory_without_other_findings(self):
        self.assert_empty_actual_conversion(dev_only=True)

    @unittest.skipUnless(
        shutil.which("nub") and os.environ.get("SUBMISSION_TEST_SYFT"),
        "nub and released Syft are required for empty-inventory conversion",
    )
    def test_actual_dependency_empty_inventory_without_other_findings(self):
        self.assert_empty_actual_conversion(dev_only=False)

    @unittest.skipUnless(
        os.environ.get("SUBMISSION_TEST_SYFT"),
        "Set SUBMISSION_TEST_SYFT to a released Syft binary",
    )
    def test_actual_syft_conversion_and_atomic_publication(self):
        self.importer["dependencies"]["shared"] = SHARED
        self.fixture()
        for relative_path, action in (
            (".github/workflows/first-party.yml", "actions/checkout"),
            (store_location(DEV) + "/.github/workflows/bundled.yml", "bundled/action"),
        ):
            path = self.project / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "name: fixture\non: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n"
                "    steps:\n      - uses: " + action + "@v1\n"
            )
        self.helper.configs(self.state)
        raw = json.loads(
            self.helper.execute(
                [
                    os.environ["SUBMISSION_TEST_SYFT"],
                    "scan",
                    "dir:" + str(self.project),
                    "--config",
                    str(self.state / "syft.yaml"),
                    "--source-name",
                    "fixture",
                    "--source-version",
                    self.context["sha"],
                    "--exclude",
                    self.helper.EXCLUDE,
                    "-o",
                    "syft-json",
                ],
                self.state,
                self.state,
            )
        )
        npm_ids = {p["id"] for p in raw["artifacts"] if p["type"] == "npm"}
        shared = next(
            p for p in raw["artifacts"] if p["type"] == "npm" and p["name"] == "shared"
        )
        app = next(
            p for p in raw["artifacts"] if p["type"] == "npm" and p["name"] == "app"
        )
        # Syft identifies the same purl for every location; keep the qualifier change uniform.
        for package in raw["artifacts"]:
            if package["id"] in npm_ids and package["name"] == "app":
                package["purl"] += "?vcs_url=https%3A%2F%2Fexample.com%2Frepo"
        action = next(
            p
            for p in raw["artifacts"]
            if p["purl"].startswith("pkg:github/actions/checkout@")
        )
        raw["artifactRelationships"].extend(
            [
                {
                    "parent": shared["id"],
                    "child": action["id"],
                    "type": "dependency-of",
                },
                {"parent": action["id"], "child": app["id"], "type": "dependency-of"},
            ]
        )
        for name, value in (
            ("raw.json", raw),
            ("listing.json", self.listing()),
            ("inventory.json", self.inventory()),
            ("context.json", self.context),
        ):
            (self.state / name).write_text(json.dumps(value))
        (self.state / "inventory.stderr").write_bytes(b"")
        args = argparse.Namespace(
            state=str(self.state),
            project=str(self.project),
            source=str(self.project),
            syft=os.environ["SUBMISSION_TEST_SYFT"],
            raw=str(self.state / "raw.json"),
            listing=str(self.state / "listing.json"),
            inventory=str(self.state / "inventory.json"),
            context=str(self.state / "context.json"),
            inventory_stderr=str(self.state / "inventory.stderr"),
        )
        artifact = self.helper.finish(args)
        self.assertTrue((self.state / "published" / artifact).is_file())
        final = self.helper.load(self.state / "published/snapshot.json")
        self.assertEqual(final["sha"], self.context["sha"])
        self.assertIn("web/.github/workflows/first-party.yml", final["manifests"])
        self.assertFalse(any("bundled" in key for key in final["manifests"]))
        npm = final["manifests"]["web/nub.lock"]["resolved"]
        self.assertEqual(npm["pkg:npm/shared@1.0.0"]["relationship"], "direct")
        self.assertIn(action["purl"], npm["pkg:npm/app@1.0.0"]["dependencies"])
        self.assertEqual(
            npm["pkg:npm/app@1.0.0"]["package_url"],
            "pkg:npm/app@1.0.0?vcs_url=https%3A%2F%2Fexample.com%2Frepo",
        )
        self.assertNotIn("pkg:npm/dev@1.0.0", npm)
        actions = final["manifests"]["web/.github/workflows/first-party.yml"][
            "resolved"
        ]
        self.assertEqual(
            actions[action["purl"]]["dependencies"], ["pkg:npm/shared@1.0.0"]
        )
        with self.assertRaisesRegex(ValueError, "stale publication"):
            self.helper.finish(args)
        failed = self.state / "failed-publication"
        failed.mkdir(mode=0o700)
        self.helper.configs(failed)
        args.state = str(failed)
        replace = os.replace

        def reject_publication(source, destination):
            if Path(destination).name == "published":
                raise OSError("publication rename failed")
            replace(source, destination)

        with (
            patch.object(self.helper.os, "replace", side_effect=reject_publication),
            self.assertRaisesRegex(OSError, "publication rename failed"),
        ):
            self.helper.finish(args)
        self.assertFalse((failed / "published").exists())
        self.assertFalse((failed / "publication-pending").exists())
        cli_state = self.state / "cli-run"
        cli_state.mkdir(mode=0o700)
        helper_path = cli_state / "helper.py"
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(Path(__file__).resolve()),
                "--extract",
                str(helper_path),
            ],
            check=True,
            capture_output=True,
            timeout=10,
        )
        completed = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(helper_path),
                "finish",
                "--state",
                str(cli_state),
                "--project",
                str(self.project),
                "--source",
                str(self.project),
                "--raw",
                args.raw,
                "--listing",
                args.listing,
                "--inventory",
                args.inventory,
                "--inventory-stderr",
                args.inventory_stderr,
                "--context",
                args.context,
                "--syft",
                args.syft,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        cli_snapshot = self.helper.load(cli_state / "published/snapshot.json")
        self.assertEqual(cli_snapshot["manifests"]["web/nub.lock"]["resolved"], npm)

    def test_failed_conversion_and_missing_warning_file_never_publish(self):
        raw = self.fixture()
        self.helper.configs(self.state)
        for name, value in (
            ("raw.json", raw),
            ("listing.json", self.listing()),
            ("inventory.json", self.inventory()),
            ("context.json", self.context),
        ):
            (self.state / name).write_text(json.dumps(value))
        args = argparse.Namespace(
            state=str(self.state),
            project=str(self.project),
            source=str(self.project),
            syft="not-used",
            raw=str(self.state / "raw.json"),
            listing=str(self.state / "listing.json"),
            inventory=str(self.state / "inventory.json"),
            context=str(self.state / "context.json"),
            inventory_stderr=str(self.state / "inventory.stderr"),
        )
        with self.assertRaises(FileNotFoundError):
            self.helper.finish(args)
        (self.state / "inventory.stderr").write_bytes(b"warning: missing package")
        with self.assertRaisesRegex(ValueError, "warning"):
            self.helper.finish(args)
        (self.state / "inventory.stderr").write_bytes(b"")
        with (
            patch.object(
                self.helper, "execute", side_effect=ValueError("conversion failed")
            ),
            self.assertRaisesRegex(ValueError, "conversion failed"),
        ):
            self.helper.finish(args)
        self.assertFalse((self.state / "published").exists())


def extract(destination):
    destination = Path(destination)
    with destination.open("x") as stream:
        stream.write(helper_source())


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--extract":
        extract(sys.argv[2])
    else:
        unittest.main()
