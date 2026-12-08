"""Exercise the installed launchers and path guards without a live cluster."""
from __future__ import annotations

import json
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "common"))
import lab_runtime
import pipeline_adapt
import project_runtime
import remote_guard


class InstalledSkills(unittest.TestCase):
    def setUp(self):
        self.fixture = tempfile.TemporaryDirectory()
        self.addCleanup(self.fixture.cleanup)
        self.home = Path(self.fixture.name).resolve()
        self.log = self.home / "calls.jsonl"
        self.kube = self.home / "kubectl"
        self.kube.symlink_to(ROOT / "tests/mock_kubectl.py")
        self.cfg = self.home / ".config/med-lab/config.env"
        self.skills = self.home / "skills"
        self.env = dict(os.environ, HOME=str(self.home), LAB_CONFIG=str(self.cfg),
                        PATH=f"{self.home}{os.pathsep}{os.environ['PATH']}", MOCK_LAB_LOG=str(self.log))
        self.result(self.install())

    def install(self, *args):
        return self.call("bash", ROOT / "install.sh", "--cluster-user", "tester", "--target", self.skills, *args)

    def call(self, *argv, scenario="", input=None):
        return subprocess.run([str(arg) for arg in argv], input=input,
                              env=dict(self.env, MOCK_LAB_SCENARIO=scenario),
                              text=True, capture_output=True, timeout=20)

    def result(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def rejected(self, result, reason):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(reason, result.stderr)

    def records(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def append_config(self, value):
        with self.cfg.open("a") as file:
            file.write(value + "\n")

    def pod_script(self, command, scenario=""):
        path = self.skills / "med-pod-exec-lab/scripts/lab_config.sh"
        return self.call("bash", "-c", f'source "$1" && {command}', "fixture", path, scenario=scenario)

    def adapter(self, skill, *args, scenario=""):
        return self.call(sys.executable, self.skills / f"{skill}-pipeline-lab/scripts/pipeline_adapt.py",
                         *args, scenario=scenario)

    def gpu(self, *args, scenario=""):
        return self.call(sys.executable, self.skills / "med-gpu-job-lab/scripts/gpu_job.py",
                         *args, scenario=scenario)

    def test_installer_private_and_preserves_upgrade(self):
        self.assertEqual(self.cfg.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.cfg.with_name("registry.env").exists())
        old = self.skills / "med-pod-exec-lab/extra.txt"
        old.write_text("user changes")
        self.rejected(self.install(), "skills already exist")
        self.assertEqual(old.read_text(), "user changes")
        self.result(self.install("--force"))
        backups = list(self.home.glob(".med-lab-backup-*/med-pod-exec-lab/extra.txt"))
        self.assertEqual([p.read_text() for p in backups], ["user changes"])
        self.assertEqual(len(list(self.cfg.parent.glob(".med-lab-config-*/previous.env"))), 1)
        for path in self.skills.glob("*-lab"):
            self.assertIn(f"name: {path.name}", (path / "SKILL.md").read_text())
            script = path / "scripts/lab_config.sh"
            self.assertFalse(script.is_symlink())
            self.result(self.call("bash", "-n", script))

    def test_installer_rejects_symlink_destination(self):
        dest = self.home / "linked"
        dest.symlink_to(self.skills, target_is_directory=True)
        self.rejected(self.install("--target", dest, "--force"), "expected an owned directory")
        self.assertTrue(dest.is_symlink())

    def test_config_must_be_private_literal_and_unique(self):
        self.cfg.chmod(0o644)
        self.rejected(self.pod_script("lab_pod"), "mode 600")
        self.cfg.chmod(0o600)
        self.append_config("LAB_WORK_ROOT=/home/tester/second-work")
        self.rejected(self.pod_script("lab_pod"), "duplicate assignment")
        self.assertEqual(self.records(), [])

    def test_new_and_legacy_config_use_the_same_checked_exec(self):
        self.append_config("LAB_EXEC_SU=1")
        self.assertEqual(self.result(self.pod_script("lab_pod")), "analysis")
        self.assertEqual(self.result(self.pod_script("lab_exec -- 'id'")), "checked shell")
        self.rejected(self.pod_script("lab_exec -- 'touch unexpected'"), "use plan-exec")
        cmd = "printf test | lab_exec_stdin --project /home/tester/project --confirm " + "a" * 64
        self.assertEqual(self.result(self.pod_script(cmd)), "test")
        shell = [r["payload"] for r in self.records() if "payload" in r]
        self.assertEqual([r["mode"] for r in shell], ["shell", "shell"])
        self.assertEqual([r["uid"] for r in shell], [1201, 1201])
        self.assertNotIn("LAB_EXEC_SU", shell[0]["cfg"])

    def test_identity_and_pod_rejections_never_exec(self):
        for scenario, reason in [
            ("wrong-user", "does not match"), ("whoami-down", "authenticate"),
            ("root", "non-root UID/GID"), ("privileged", "non-root UID/GID"),
            ("multi-pod", "set LAB_POD"), ("multi-container", "set LAB_CONTAINER"),
        ]:
            with self.subTest(scenario=scenario):
                self.rejected(self.pod_script("lab_exec -- 'id'", scenario), reason)
        self.assertFalse(any(r["command"][0] == "exec" for r in self.records()))

    def test_environment_check_uses_guard_in_read_only_mode(self):
        path = self.skills / "med-pod-exec-lab/scripts/check_remote_env.sh"
        self.assertEqual(self.result(self.call("bash", path)), "REMOTE_ENV_READY")
        self.assertEqual(self.records()[-1]["payload"]["mode"], "check")

    def test_pipeline_write_scope_and_extra_fail_before_kubernetes(self):
        for extra, reason in [
            (["--results", "/home/maintainer/Lab/out"], "below /home/tester"),
            (["--results", "/home/tester"], "below /home/tester"),
            (["--results", "/home/tester/project", "--work", "/home/tester/elsewhere"], "below /home/tester/project"),
            (["--results", "/home/tester/lab-results/../other"], "literal components"),
            (["--results", "/home/tester/lab-results/tester", "--extra", "--example"], "was removed"),
            (["--results", "/home/tester/lab-results/tester", "--padj", "0.05"], "unexpected"),
            (["--results", "/home/tester/lab-results/tester", "--species", "hg38"], "repeated"),
        ]:
            with self.subTest(extra=extra):
                self.rejected(self.adapter("rnaseq", "plan", "run", "--fastq", "/home/tester/reads",
                                           "--species", "hg38", *extra), reason)
        self.assertEqual(self.records(), [])

    def test_pipeline_plans_and_runs_all_three_through_guard(self):
        for skill, role, extra in [
            ("rnaseq", "--results", ["--strand", "reverse"]),
            ("cutrun", "--outdir", ["--assay", "cutrun"]),
            ("atacseq", "--outdir", ["--preset", "quick"]),
        ]:
            with self.subTest(skill=skill):
                args = ["--use-existing", "run", role, f"/home/tester/my-project/{skill}",
                        "--fastq", "/home/tester/reads", "--species", "hg38", "--resume", *extra]
                self.result(self.adapter(skill, "plan", *args))
                self.assertEqual(self.records()[-1]["payload"]["mode"], "plan")
                self.assertFalse((self.cfg.parent / "adapt").exists() and skill == "rnaseq")
                self.result(self.adapter(skill, "refresh"))
                self.result(self.adapter(skill, "check", "--deep"))
                plan = json.loads(self.result(self.adapter(skill, "plan", *args)))
                payload = self.records()[-1]["payload"]
                self.assertEqual(payload["mode"], "plan")
                self.assertIn("--resume", payload["argv"])
                self.assertEqual(payload["reads"], [["/home/tester/reads", "fastq"]])
                self.result(self.adapter(skill, "run", "--confirm", plan["plan_id"], *args))
                self.assertEqual(self.records()[-1]["payload"]["mode"], "pipeline")
        self.assertEqual(len(list((self.cfg.parent / "adapt").glob("*.json"))), 3)

    def test_incompatible_help_stops_before_execution(self):
        self.rejected(self.adapter("rnaseq", "run", "--confirm", "a" * 64, "run", "--fastq", "/home/tester/reads",
                                   "--results", "/home/tester/lab-results/project", "--species", "hg38",
                                   scenario="incompatible"), "DRIFT")
        self.assertFalse((self.cfg.parent / "adapt").exists())
        self.assertFalse(any(row.get("payload", {}).get("mode") == "pipeline" for row in self.records()))

    def test_fresh_run_disables_native_resume_defaults(self):
        for skill, output, options in (
            ("rnaseq", "--results", []), ("cutrun", "--outdir", ["--assay", "cutrun"]),
            ("atacseq", "--outdir", []),
        ):
            with self.subTest(skill=skill):
                self.result(self.adapter(skill, "plan", "run", output, "/home/tester/project",
                                         "--fastq", "/home/tester/reads", "--species", "hg38", *options))
                argv = self.records()[-1]["payload"]["argv"]
                self.assertIn("--no-resume", argv)
                self.assertNotIn("--resume", argv)

    def test_installed_snapshots_cover_every_required_file(self):
        for skill in ("rnaseq", "cutrun", "atacseq"):
            with self.subTest(skill=skill):
                refs = self.skills / f"{skill}-pipeline-lab/references"
                spec = json.loads((refs / "adapt_spec.json").read_text())
                snapshot = json.loads((refs / "code_snapshot.json").read_text())
                names = set(snapshot["files"])
                required = set(spec["files"])
                self.assertLessEqual(required, names)
                self.assertLessEqual(names, required | set(spec.get("optional_files", [])))
                for checksum in snapshot["files"].values():
                    self.assertRegex(checksum, r"^[a-f0-9]{64}$")

    def test_pipeline_never_uses_cached_flags_after_verification_failure(self):
        self.result(self.adapter("rnaseq", "refresh"))
        args = ["run", "--confirm", "a" * 64, "run", "--fastq", "/home/tester/reads",
                "--results", "/home/tester/lab-results/run-1", "--species", "hg38"]
        self.rejected(self.adapter("rnaseq", *args, scenario="hashes-down"), "cannot read reviewed files")
        modes = [r["payload"]["mode"] for r in self.records() if "payload" in r]
        self.assertNotIn("pipeline", modes)

    def test_cutrun_configured_modules_are_passed_as_literal_names(self):
        args = ["plan", "--use-existing", "downstream", "--results", "/home/tester/project",
                "--species", "hg38", "--analysis-profile", "basic", "--modules"]
        modules = "peak_comparison,analysis.audit-1"
        self.result(self.adapter("cutrun", *args, modules))
        payload = self.records()[-1]["payload"]
        self.assertEqual(payload["options"]["modules"], modules)
        self.assertEqual(payload["argv"][-4:], ["--analysis-profile", "basic", "--modules", modules])
        before = self.records()
        self.rejected(self.adapter("cutrun", *args, "analysis.audit/other"), "distinct supported names")
        self.assertEqual(self.records(), before)

    def test_downstream_background_is_handled_by_the_supervisor(self):
        for skill, flag in (("rnaseq", "--results"), ("cutrun", "--results"), ("atacseq", "--outdir")):
            with self.subTest(skill=skill):
                self.result(self.adapter(skill, "plan", "--use-existing", "downstream", flag,
                                         "/home/tester/project", "--species", "hg38", "--background"))
                payload = self.records()[-1]["payload"]
                self.assertIs(payload["options"]["background"], True)
                self.assertNotIn("--background", payload["argv"])

    def gpu_fixture(self):
        self.append_config("LAB_GPU_HOME_PVC=home-tester")
        self.append_config("LAB_GPU_SHARED_PVC=lab-readonly")
        self.append_config("LAB_GPU_IMAGE_PULL_SECRET=harbor-tester")
        return ["--name", "job-1", "--image", "base.med.thu/lab/example@sha256:" + "a" * 64,
                "--workdir", "/home/tester/lab-work/project", "--script", "printf test"]

    def test_gpu_plan_and_submit_use_nonprivileged_pod_without_secret_data(self):
        args = self.gpu_fixture()
        self.assertEqual(self.result(self.gpu("check")), "GPU_ENV_READY")
        plan = json.loads(self.result(self.gpu("plan", *args)))
        creates = [row["command"] for row in self.records() if row.get("command", [None])[0] == "create"]
        self.assertEqual(sum("--dry-run=server" in call for call in creates), 1)
        self.assertEqual(len([row for row in self.records() if "job" in row]), 1)
        self.result(self.gpu("submit", "--confirm", plan["plan_id"], *args))
        job = [row["job"] for row in self.records() if "job" in row][-1]
        spec = job["spec"]["template"]["spec"]
        self.assertEqual(lab_runtime.pod_identity(spec, "analysis"), (1201, 1201))
        self.assertFalse(spec["automountServiceAccountToken"])
        self.assertTrue(spec["containers"][0]["securityContext"]["readOnlyRootFilesystem"])
        project_mount = spec["containers"][0]["volumeMounts"][1]
        self.assertEqual(project_mount["mountPath"], "/home/tester/lab-work/project")
        self.assertEqual(project_mount["subPath"], "lab-work/project")
        self.assertNotIn("/home/tester", [mount["mountPath"] for mount in spec["containers"][0]["volumeMounts"]])
        self.assertTrue(spec["volumes"][2]["persistentVolumeClaim"]["readOnly"])
        self.assertNotIn("password", json.dumps(job).lower())

    def test_gpu_blocks_legacy_cleanup_and_admission_mutations(self):
        marker = self.home / "keep.txt"
        marker.write_text("keep")
        script = self.skills / "med-gpu-job-lab/scripts/render_values.sh"
        self.rejected(self.call("bash", script, "--cleanup", marker), "retired")
        self.assertEqual(marker.read_text(), "keep")
        self.rejected(self.gpu("submit", "--confirm", "a" * 64, *self.gpu_fixture(),
                               scenario="mutated-job"), "non-root UID/GID")
        creates = [row["command"] for row in self.records() if row.get("command", [None])[0] == "create"]
        self.assertEqual(len(creates), 1)
        self.assertIn("--dry-run=server", creates[0])

    def test_gpu_stops_before_submit_when_admission_injects_environment(self):
        args = self.gpu_fixture()
        for scenario in ("mutated-job-env", "mutated-job-env-from"):
            with self.subTest(scenario=scenario):
                self.rejected(self.gpu("submit", "--confirm", "a" * 64, *args, scenario=scenario),
                              "admission added environment variables or sources")
        creates = [row["command"] for row in self.records() if row.get("command", [None])[0] == "create"]
        self.assertEqual(len(creates), 2)
        self.assertTrue(all("--dry-run=server" in call for call in creates))

    def test_gpu_stops_before_submit_if_admission_broadens_write_scope(self):
        self.rejected(self.gpu("submit", "--confirm", "a" * 64, *self.gpu_fixture(),
                               scenario="mutated-job-home"), "admission changed the Job's volume mounts")
        creates = [row["command"] for row in self.records() if row.get("command", [None])[0] == "create"]
        self.assertEqual(len(creates), 1)
        self.assertIn("--dry-run=server", creates[0])

    def test_gpu_requires_reuse_approval_for_nonempty_project(self):
        args = self.gpu_fixture()
        self.rejected(self.gpu("plan", *args, scenario="gpu-existing"), "plan with --use-existing")
        self.assertFalse(any("job" in row for row in self.records()))
        plan = json.loads(self.result(self.gpu("plan", *args, "--use-existing", scenario="gpu-existing")))
        self.assertTrue(plan["project_entries"])

class LocalGuards(unittest.TestCase):
    def setUp(self):
        self.fixture = tempfile.TemporaryDirectory()
        self.addCleanup(self.fixture.cleanup)
        self.root = Path(self.fixture.name).resolve()
        self.uid = os.getuid()

    def test_every_packaged_pipeline_matches_all_declared_roles(self):
        import install
        dirs = sorted(ROOT.glob("*-pipeline-lab"))
        self.assertEqual({p.name for p in dirs}, {n for n in install.SKILLS if n.endswith("-pipeline-lab")})
        for directory in dirs:
            with self.subTest(skill=directory.name):
                refs = directory / "references"
                spec = json.loads((refs / "adapt_spec.json").read_text())
                snapshot = json.loads((refs / "code_snapshot.json").read_text())
                flags = pipeline_adapt.capabilities({
                    entry: (refs / "generated" / f"help_{entry}.txt").read_text()
                    for entry in spec["entrypoints"]})
                self.assertEqual(flags, snapshot["capabilities"])
                self.assertEqual(pipeline_adapt.interface_gaps(spec, flags), ([], []))

    def test_implicit_and_optional_flag_drift(self):
        refs = ROOT / "rnaseq-pipeline-lab/references"
        spec = json.loads((refs / "adapt_spec.json").read_text())
        flags = json.loads((refs / "code_snapshot.json").read_text())["capabilities"]
        flags["downstream"].remove("--msigdb-allow-download")
        flags["run"].remove("--no-resume")
        flags["run"].remove("--align-only")
        required, optional = pipeline_adapt.interface_gaps(spec, flags)
        self.assertIn("downstream: --msigdb-allow-download", required)
        self.assertIn("run: --no-resume", required)
        self.assertIn("run: align_only", optional)

    def test_design_view_has_fixed_paths_and_rejects_links(self):
        request = dict(view="design", pipeline="cutrun")
        project = self.root / "project"
        path = project / "_automation/inputs/manifest.csv"
        path.parent.mkdir(parents=True)
        path.write_text("sample,group\nA,control\n")
        (project / "unrelated.csv").write_text("private")
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(project_runtime.inspect(request, project, {}), 0)
        tables = json.loads(output.getvalue())["current_design"]
        self.assertEqual(list(tables), ["_automation/inputs/manifest.csv"])
        self.assertEqual(next(iter(tables.values()))["csv"], path.read_text())
        path.unlink()
        path.symlink_to(project / "unrelated.csv")
        with self.assertRaisesRegex(ValueError, "regular path"):
            project_runtime.inspect(request, project, {})

    def test_existing_design_is_not_a_new_initialization(self):
        summary = dict(state="wrapper_completed", artifacts=[
            dict(path="manifest.csv", bytes=42, new_or_changed=False)])
        result = project_runtime.acceptance(summary, dict(pipeline="cutrun"), dict(plan=dict(action="init")))
        self.assertEqual(result["state"], "evidence_missing_or_inherited")
        summary["artifacts"][0]["new_or_changed"] = True
        result = project_runtime.acceptance(summary, dict(pipeline="cutrun"), dict(plan=dict(action="init")))
        self.assertEqual(result["state"], "design_created")

    def test_cutrun_summary_cannot_hide_failures_or_incomplete_outputs(self):
        path = self.root / "module_status_summary.json"
        counts = dict(PASS=1, FAIL=0, RUNNING=0, SKIP=1)
        valid = dict(status="PASS", counts=counts, module_count=2, required_failures=[],
                     optional_failures=[], invalid_output_contracts=[])
        def evaluate(data):
            path.write_text(json.dumps(data))
            item = dict(path=str(path), bytes=path.stat().st_size, new_or_changed=True)
            try:
                item["module_summary"] = project_runtime.cutrun_summary(path, self.root)
            except ValueError:
                item["module_summary"] = None
            ledger = dict(path="module_status.tsv", bytes=10, new_or_changed=True, status_counts={"FAIL": 1})
            return project_runtime.acceptance(dict(state="wrapper_completed", artifacts=[item, ledger]),
                                              dict(pipeline="cutrun"), dict(plan=dict(action="downstream")))["state"]
        self.assertEqual(evaluate(valid), "key_artifacts_verified")
        for change in [dict(status="PARTIAL"), dict(status="INCOMPLETE"), dict(required_failures=["A"]),
                       dict(optional_failures=["B"]), dict(invalid_output_contracts=["C"]),
                       dict(counts=dict(counts, SKIP=0, FAIL=1)), dict(counts=dict(counts, PASS=0, SKIP=2)),
                       dict(counts=dict(counts, SKIP=0, RUNNING=1))]:
            with self.subTest(change=change):
                self.assertEqual(evaluate(dict(valid, **change)), "module_review_required")
        for data in [{}, None, dict(valid, counts={"PASS": "1"}), dict(valid, module_count=10)]:
            self.assertEqual(evaluate(data), "invalid_module_summary")

    def test_paths_cannot_follow_directory_link_or_external_hardlink(self):
        owned = self.root / "work"
        owned.mkdir()
        outside = self.root / "other"
        outside.mkdir()
        alias = owned / "alias"
        alias.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink or non-directory"):
            remote_guard.write_directory(alias / "new", self.uid, create=True)
        self.assertFalse((outside / "new").exists())
        with self.assertRaisesRegex(ValueError, "symlink leaves"):
            remote_guard.checked_tree(owned, [owned], [], self.uid)
        alias.unlink()
        old = outside / "file.txt"
        old.write_text("keep")
        os.link(old, owned / "linked.txt")
        with self.assertRaisesRegex(ValueError, "hard link"):
            remote_guard.checked_tree(owned, [owned], [], self.uid)

    def test_dedicated_declared_input_link_is_accepted(self):
        owned = self.root / "work"
        owned.mkdir()
        source = self.root / "inputs"
        source.mkdir()
        (source / "reads.txt").write_text("reads")
        (owned / "reads.txt").symlink_to(source / "reads.txt")
        remote_guard.checked_tree(owned, [owned], [source], self.uid)

    def test_read_only_check_refuses_nested_writable_mount(self):
        with mock.patch.object(remote_guard.os, "statvfs",
                               return_value=mock.Mock(f_flag=remote_guard.os.ST_RDONLY)):
            self.assertEqual(remote_guard.read_only(self.root, [(self.root, True)]), self.root)
            with self.assertRaisesRegex(ValueError, "read-only mount"):
                remote_guard.read_only(self.root, [(self.root, True), (self.root / "nested", False)])

    def test_environment_check_finds_conda_tools_under_bin(self):
        home = self.root / "home"
        home.mkdir()
        shared = self.root / "shared"
        cfg = lab_runtime.validate_config({"LAB_CLUSTER_USER": "tester", "LAB_CODE_ROOT": str(shared)})
        cfg.update(LAB_HOME=str(home), LAB_WORK_ROOT=str(home / "work"),
                   LAB_RESULTS_ROOT=str(home / "results"), LAB_SCRATCH=str(home / "scratch"),
                   LAB_CONDA_BIN=str(shared / "conda/bin"))
        for key in ("LAB_CODE_RNA", "LAB_CODE_CUT", "LAB_CODE_ATAC"):
            Path(cfg[key]).mkdir(parents=True)
        nextflow = Path(cfg["LAB_NEXTFLOW"])
        nextflow.parent.mkdir(parents=True)
        nextflow.touch(mode=0o700)
        for key, executable in (("LAB_UPSTREAM_ENV", "STAR"), ("LAB_DOWNSTREAM_ENV", "Rscript"),
                                ("LAB_CHIPSEQ_ENV", "bowtie2")):
            bin_path = Path(cfg[key]) / "bin"
            bin_path.mkdir(parents=True)
            (bin_path / executable).touch(mode=0o700)
        for species in ("hg38", "mm39"):
            bundle = Path(cfg["LAB_REFERENCE"]) / "CUTnRUN" / f"{species}_20261102_v1"
            bundle.mkdir(parents=True)
            (bundle / "reference_bundle.json").write_text("{}")
        request = {"cfg": cfg, "mode": "check", "uid": self.uid, "gid": os.getgid()}
        umask = os.umask(0o077)
        try:
            with mock.patch.multiple(remote_guard, verify_identity=mock.DEFAULT, verify_isolation=mock.DEFAULT,
                                     mount_table=mock.DEFAULT,
                                     write_directory=mock.DEFAULT), mock.patch.object(
                                         remote_guard, "read_only", side_effect=lambda path, mounts: path.resolve(strict=True)):
                with redirect_stdout(StringIO()) as output:
                    remote_guard.main(request)
                self.assertEqual(output.getvalue().strip(), "REMOTE_ENV_READY")
                nextflow.chmod(0o600)
                with self.assertRaisesRegex(ValueError, "cannot execute"):
                    remote_guard.main(request)
        finally:
            os.umask(umask)

    def test_input_requires_read_only_mount_and_contained_links(self):
        source = self.root / "inputs"
        source.mkdir()
        with self.assertRaisesRegex(ValueError, "read-only mount"):
            remote_guard.check_input_tree(source, [(source, False)])
        (source / "outside").symlink_to(self.root)
        with mock.patch.object(remote_guard.os, "statvfs",
                               return_value=mock.Mock(f_flag=remote_guard.os.ST_RDONLY)):
            with self.assertRaisesRegex(ValueError, "input link leaves"):
                remote_guard.check_input_tree(source, [(source, True)])

    def test_pipeline_plan_checks_paths_without_creating_dirs(self):
        fake_home = self.root / "member"
        fake_home.mkdir()
        code = self.root / "read-only"
        code.mkdir()
        (code / "wrapper.sh").write_text("printf 'fixture\\n'\n")
        reads = fake_home / "reads"
        reads.mkdir()
        cfg = lab_runtime.validate_config({"LAB_CLUSTER_USER": "tester"})
        cfg.update(LAB_HOME=str(fake_home), LAB_WORK_ROOT=str(fake_home / "work"),
                   LAB_RESULTS_ROOT=str(fake_home / "results"), LAB_SCRATCH=str(fake_home / "scratch"),
                   LAB_CONDA_BIN=str(code), LAB_CONDA_ROOT=str(code), LAB_REFERENCE=str(code),
                   LAB_NEXTFLOW=str(code / "wrapper.sh"), LAB_CHIPSEQ_ENV=str(code))
        proof = {"git_head": "fake", "files": {"wrapper.sh": "0" * 64}}
        output = fake_home / "results/project"
        work = output / "_automation/work"
        request = {
            "cfg": cfg, "mode": "plan", "uid": self.uid, "gid": os.getgid(), "pipeline": "atac",
            "code": str(code), "files": ["wrapper.sh"], "argv": ["wrapper.sh"],
            "expected": proof, "output": str(output), "action": "run",
            "options": {"species": "hg38"}, "target": {"pod": "fixture"}, "use_existing": False,
            "reads": [[str(reads), "fastq"]],
        }
        with mock.patch.multiple(remote_guard, verify_identity=mock.DEFAULT, verify_isolation=mock.DEFAULT,
                                 mount_table=mock.DEFAULT,
                                 hashes=mock.DEFAULT), mock.patch.object(
                                     remote_guard, "read_only", side_effect=lambda path, mounts: path), mock.patch(
                                         "filesystem_guard.isolated_command", side_effect=lambda *args: args[-1]):
            with mock.patch.object(remote_guard.hashes, "return_value", proof):
                umask = os.umask(0o077)
                try:
                    with redirect_stdout(StringIO()) as output_stream:
                        remote_guard.main(request)
                    plan = json.loads(output_stream.getvalue())
                    self.assertEqual(plan["work"], str(work))
                    self.assertFalse(output.exists())
                    self.assertFalse((fake_home / "scratch").exists())
                    with self.assertRaisesRegex(ValueError, "plan changed"):
                        remote_guard.main(dict(request, mode="pipeline", confirm="b" * 64))
                    self.assertFalse(output.exists())
                    sample = reads / "example.fastq.gz"
                    sample.write_bytes(b"synthetic")
                    with self.assertRaisesRegex(ValueError, "plan changed"):
                        remote_guard.main(dict(request, mode="pipeline", confirm=plan["plan_id"]))
                    self.assertFalse(output.exists())
                    with redirect_stdout(StringIO()) as revised:
                        remote_guard.main(request)
                    changed = json.loads(revised.getvalue())
                    self.assertEqual(changed["input_revisions"][str(reads)]["files"], 1)
                    sample.write_bytes(b"replaced")
                    with self.assertRaisesRegex(ValueError, "plan changed"):
                        remote_guard.main(dict(request, mode="pipeline", confirm=changed["plan_id"]))
                    sample.unlink()
                    output.parent.mkdir()
                    output.symlink_to(reads)
                    with self.assertRaisesRegex(ValueError, "symlink or non-directory"):
                        remote_guard.main(dict(request, mode="pipeline"))
                    self.assertFalse(work.exists())
                    self.assertEqual(list(reads.iterdir()), [])
                    output.unlink()
                    with redirect_stdout(StringIO()) as output_stream:
                        remote_guard.main(request)
                    plan = json.loads(output_stream.getvalue())
                    self.assertEqual(remote_guard.main(dict(request, mode="pipeline", confirm=plan["plan_id"])), 0)
                    (record,) = project_runtime.records(output)
                    self.assertEqual(record["exit_code"], 0)
                    self.assertEqual((project_runtime.run_directory(output) / record["run_id"] / "run.log").read_text(),
                                     "fixture\n")
                    with self.assertRaisesRegex(ValueError, "project already exists"):
                        remote_guard.main(request)
                    existing = dict(request, use_existing=True)
                    report = output / "results" / "old.tsv"
                    report.parent.mkdir()
                    report.write_text("old\n")
                    with redirect_stdout(StringIO()) as output_stream:
                        remote_guard.main(existing)
                    reusing = json.loads(output_stream.getvalue())
                    self.assertIn(str(report.parent), [row["path"] for row in reusing["write_scope"][0]["entries"]])
                    report.write_text("new\n")
                    with self.assertRaisesRegex(ValueError, "plan changed"):
                        remote_guard.main(dict(existing, mode="pipeline", confirm=reusing["plan_id"]))
                finally:
                    os.umask(umask)

    def test_cache_seeding_keeps_shared_source_and_existing_private_file(self):
        source = self.root / "shared.rds"
        source.write_bytes(b"shared")
        dest = self.root / "private.rds"
        seed = {"source": str(source), "destination": str(dest), "sha256": remote_guard.checksum(source)}
        remote_guard.seed_caches([seed])
        dest.write_bytes(b"private")
        with self.assertRaises(FileExistsError):
            remote_guard.seed_caches([seed])
        self.assertEqual(source.read_bytes(), b"shared")
        self.assertEqual(dest.read_bytes(), b"private")

    def test_result_evidence_uses_run_baselines_instead_of_clock(self):
        path = self.root / "result.tsv"
        path.write_text("result")
        signature = project_runtime.file_stamp(path)
        record = {"started_ns": signature[3] + 10**12, "artifacts_before": {}}
        self.assertTrue(project_runtime.new_evidence(path, signature, record))
        record.update(finished_at="complete", artifacts_after={str(path): signature})
        path.write_text("a later run has replaced this result")
        self.assertFalse(project_runtime.new_evidence(path, project_runtime.file_stamp(path), record))
        record["artifacts_before"][str(path)] = signature
        self.assertFalse(project_runtime.new_evidence(path, signature, record))

    def test_ssh_requires_matching_pod_and_nonroot_user(self):
        with self.assertRaisesRegex(ValueError, "different Pod"):
            remote_guard.ssh_identity("tester", self.root, "wrong-host.invalid")
        with mock.patch.object(remote_guard.os, "getuid", return_value=0):
            with self.assertRaisesRegex(ValueError, "non-root"):
                remote_guard.ssh_identity("tester", self.root, os.uname().nodename)

    def test_ssh_defaults_and_alias(self):
        cfg = lab_runtime.validate_config({"LAB_CLUSTER_USER": "tester", "LAB_SSH_HOST": "LabPod"})
        self.assertEqual(cfg["LAB_SCRATCH"], "/home/tester/.med-lab/scratch")
        self.assertEqual(cfg["LAB_CODE_RNA"], "/home/machicheng/RNA-seq/Pipeline/rnaseq")
        with self.assertRaisesRegex(lab_runtime.LabError, "SSH alias"):
            lab_runtime.validate_config({"LAB_CLUSTER_USER": "tester", "LAB_SSH_HOST": "-V"})

    def test_runtime_positive_identity_and_kernel_checks(self):
        status = "NoNewPrivs: 1\nSeccomp: 2\nCapEff: 0\nCapPrm: 0\nCapAmb: 0\nCapBnd: 0\nCapInh: 0\n"
        with mock.patch.multiple(remote_guard.os, getuid=lambda: 1201, geteuid=lambda: 1201,
                                 getgid=lambda: 1201, getegid=lambda: 1201):
            account = mock.Mock(pw_name="tester", pw_dir=str(self.root))
            with mock.patch.object(remote_guard.pwd, "getpwuid", return_value=account), \
                    mock.patch.object(Path, "read_text", return_value=status):
                remote_guard.verify_identity("tester", self.root, 1201, 1201, True)
                with self.assertRaisesRegex(ValueError, "authenticated cluster account"):
                    remote_guard.verify_identity("other", self.root, 1201, 1201, True)

    def test_runtime_rejects_uid_or_gid_zero_before_other_checks(self):
        for uid, gid in [(0, 1201), (1201, 0)]:
            with self.subTest(uid=uid, gid=gid):
                with mock.patch.object(remote_guard.os, "geteuid", return_value=uid):
                    with self.assertRaisesRegex(ValueError, "non-root identity"):
                        remote_guard.verify_identity("tester", self.root, uid, gid, True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
