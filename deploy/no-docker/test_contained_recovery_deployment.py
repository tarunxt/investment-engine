"""Execute the real production deployment driver against temporary source and fake services.

No SSH, systemd, git checkout, network, migration or credential access occurs.
"""
import getpass
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import secrets
import subprocess
import sys
import textwrap
import tempfile
import unittest
from unittest.mock import patch
import yaml

REPO=Path(__file__).resolve().parents[2]
DRIVER=Path(__file__).with_name("deploy-recovery.sh")


class RollbackCheckoutProofTests(unittest.TestCase):
    def test_retry_accepts_only_the_recorded_restored_source(self):
        spec = importlib.util.spec_from_file_location("rollback_artifact", DRIVER.with_name("backend-recovery-artifact.py"))
        artifact = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(artifact)
        with tempfile.TemporaryDirectory(prefix="credx-rollback-proof-") as name:
            root = Path(name)
            app = root / "app"
            app.mkdir()
            backend = app / "backend/app/main.py"
            frontend = app / "frontend/example.ts"
            migration = app / "backend/alembic/candidate.py"
            for path in (backend, frontend, migration):
                path.parent.mkdir(parents=True, exist_ok=True)

            def git(*args):
                return artifact.git(app, *args, check=True).stdout.decode().strip()

            git("init", "-q")
            git("config", "user.email", "fixture@example.invalid")
            git("config", "user.name", "Rollback Fixture")
            backend.write_text("previous backend\n")
            frontend.write_text("previous frontend\n")
            git("add", "--", "backend", "frontend")
            git("commit", "-qm", "Previous release")
            previous = git("rev-parse", "HEAD")
            backup = root / "backup"
            original_snapshot = artifact.snapshot(app, backup, previous)

            backend.write_text("candidate backend\n")
            frontend.write_text("candidate frontend\n")
            migration.write_text("candidate migration\n")
            git("add", "--", "backend", "frontend")
            git("commit", "-qm", "Failed release")
            candidate = git("rev-parse", "HEAD")
            recorded = app / f".recovery-release-{candidate[:12]}-fixture"
            backup.rename(recorded)
            artifact.restore(app, recorded)

            self.assertIn("backend/app/main.py", git("diff", "--name-only"))
            self.assertEqual(artifact.verify_restored_checkout(app), previous)
            self.assertEqual(git("rev-parse", "HEAD"), candidate)
            recovered = artifact.snapshot(app, root / "verified", previous, restored=True)
            self.assertEqual(recovered["files"], original_snapshot["files"])

            unrelated = [(frontend, "unrelated local frontend edit\n"), (backend, "unrelated local backend edit\n")]
            for file, edit in unrelated:
                with self.subTest(file=file.name):
                    original = file.read_text()
                    file.write_text(edit)
                    with self.assertRaisesRegex(ValueError, "do not match a verified production rollback"):
                        artifact.verify_restored_checkout(app)
                    file.write_text(original)
            self.assertEqual(artifact.verify_restored_checkout(app), previous)


class ContainedDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="/tmp/investor-deploy-fixture-");self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.app=self.root/"app";self.bin=self.root/"bin"
        self.bin.mkdir();(self.app/".git").mkdir(parents=True)
        for name in ("backend/app/nested","backend/scripts","backend/alembic/versions","backend/.venv/bin","deploy/no-docker/scripts","artifacts"):
            (self.app/name).mkdir(parents=True)
        for name,value in {"backend/app/main.py":"previous","backend/app/nested/guard.py":"old-guard","backend/requirements.txt":"unchanged","backend/.env":"env-sentinel","backend/.venv/marker":"venv-sentinel","deploy/no-docker/scripts/run-backend.sh":"previous-launcher"}.items():
            (self.app/name).write_text(value)
        shutil.copyfile(DRIVER.parent / "load-env-file.sh", self.app / "deploy/no-docker/load-env-file.sh")
        self.executable(self.app/"backend/.venv/bin/python","#!/usr/bin/env bash\ncat >/dev/null\nexit 0\n")
        self.executable(self.app/"deploy/no-docker/redeploy.sh",'''#!/usr/bin/env bash
echo frontend-only-promotion >> "$FIXTURE_ROOT/commands"
[[ "$1" == frontend-only ]] || exit 1
echo candidate > "$FIXTURE_ROOT/frontend-state"
if [[ -n "${FIXTURE_FRONTEND_FAILURE:-}" ]]; then
  echo previous > "$FIXTURE_ROOT/frontend-state"
  exit 1
fi
if [[ -n "${CREDX_CONTAINED_RELEASE_DRIVER:-}" ]] && ! bash "$CREDX_CONTAINED_RELEASE_DRIVER" --post-frontend-check; then
  echo previous > "$FIXTURE_ROOT/frontend-state"
  exit 1
fi
''')
        (self.root/"frontend-state").write_text("previous")
        (self.root/"tracked.json").write_text(json.dumps([p.relative_to(self.app).as_posix() for p in self.app.rglob('*') if p.is_file() and '.venv' not in p.parts and not p.name.startswith('.env')]))
        self.state=self.root/"state.json";self.state.write_text(json.dumps({"investor-backend":"active","investor-recovery-analysis":"active"}))
        (self.root/"head").write_text("a"*40)
        self.envfile=self.root/"backend.env";self.envfile.write_text(f"CREDX_RECOVERY_MODE=1\nJWT_SIGNING_KEY={secrets.token_hex(32)}\n")
        candidate=self.root/"candidate";candidate.mkdir()
        for name in ("deploy-recovery.sh","backend-recovery-artifact.py"): shutil.copyfile(DRIVER.parent/name,candidate/name)
        shutil.copyfile(REPO / "backend/app/core/jwt_configuration.py", candidate / "jwt_configuration.py")
        (candidate / "recovery-gateway.py").write_text(
            "import os,sys,pathlib\n"
            "root=pathlib.Path(os.environ['FIXTURE_ROOT'])\n"
            "op=sys.argv[1]\n"
            "with (root/'commands').open('a') as log: log.write('gateway-'+op+'\\n')\n"
            "if os.environ.get('FIXTURE_GATEWAY_FAIL') == op: raise SystemExit(1)\n"
            "if op == 'bootstrap': (root/'gateway').touch()\n"
        )

        # Bash's SECONDS advances during real sleeps. Model that in each fixture shell
        # so readiness deadlines can be exercised without waiting two minutes.
        virtual_time = self.root / "virtual-time.bash"
        virtual_time.write_text('sleep() { SECONDS=$((SECONDS + $1)); }\n')
        self.make_shims()
        script=(REPO/"deploy/no-docker/production-deploy.sh").read_text()
        script=script.replace('APP_ROOT="${APP_ROOT:-/srv/investment-engine}"', f'APP_ROOT="{self.app}"')
        script=script.replace('APP_USER="${APP_USER:-investment-engine}"', f'APP_USER="{getpass.getuser()}"')
        script=script.replace('/etc/investor/backend.env',str(self.envfile)).replace('/run/investor-production-deploy.lock',str(self.root/"lock"))
        script=script.replace('/etc/nginx/conf.d/credx-recovery-gateway.conf',str(self.root/"gateway"))
        self.script=self.root/"workflow.sh";self.script.write_text(script)
        artifacts=self.app/"artifacts";(artifacts/"frontend.tar.gz").write_text("fixture");(artifacts/"frontend.tar.gz.sha256").write_text("fixture")
        self.environment={**os.environ,"BASH_ENV":str(virtual_time),"PATH":str(self.bin)+os.pathsep+os.environ["PATH"],"FIXTURE_ROOT":str(self.root),"FIXTURE_APP":str(self.app),"FIXTURE_PYTHON":sys.executable,"FIXTURE_MODE":"1","DEPLOY_COMMIT_SHA":"b"*40,"DEPLOY_SCOPE":"backend-only","FRONTEND_BASE_SHA":"a"*40,"REMOTE_ARTIFACT_DIR":str(artifacts),"REMOTE_ARTIFACT_FILE":"frontend.tar.gz"}

    def executable(self,path,source):
        path.write_text(source);path.chmod(0o755)

    def make_shims(self):
        common=f"#!{sys.executable}\nimport os,sys,json,pathlib,shutil\nroot=pathlib.Path(os.environ['FIXTURE_ROOT']);app=pathlib.Path(os.environ['FIXTURE_APP']);args=sys.argv[1:]\nwith (root/'commands').open('a') as log: log.write(pathlib.Path(sys.argv[0]).name+' '+' '.join(args)+'\\n')\n"
        self.executable(self.bin/"sudo",common+"""
while args and args[0] in ('-u','-H','--'):
    args=args[2:] if args[0]=='-u' else args[1:]
if args[:2]==['python3','-']:
    sys.stdin.read();mode=os.environ['FIXTURE_MODE']
    if os.getenv('FIXTURE_FAIL_POST_FRONTEND') and (root/'frontend-state').read_text().strip()=='candidate': mode='0'
    if mode=='unknown': raise SystemExit(1)
    print(mode);raise SystemExit(0)
if args and args[0]=='chown': raise SystemExit(0)
os.execvp(args[0],args)
""")
        self.executable(self.bin/"python3",common+"os.execv(os.environ['FIXTURE_PYTHON'],[os.environ['FIXTURE_PYTHON'],*args])\n")
        self.executable(self.bin/"systemctl",common+"""
states=json.loads((root/'state.json').read_text());action=args[0]
if action=='show':
    unit=args[1];prop=next((a.split('=',1)[1] for a in args if a.startswith('--property=')),'')
    if prop=='MainPID': print('123' if states.get(unit)=='active' else '0')
    elif prop=='ActiveState': print(states.get(unit,'inactive'))
    elif prop=='ExecStartPre': print('unreviewed-hook' if os.getenv('FIXTURE_HOOK') else '')
elif action=='is-active': raise SystemExit(0 if states.get(args[-1])=='active' else 3)
elif action in ('stop','start'):
    for unit in args[1:]: states[unit]='inactive' if action=='stop' else 'active'
    (root/'state.json').write_text(json.dumps(states))
else: raise SystemExit('Unexpected service mutation')
""")
        self.executable(self.bin/"git",common+"""
while args and args[0] in ('-C','-H'):
    args=args[2:] if args[0]=='-C' else args[1:]
action=args[0]
if os.getenv('FIXTURE_RESOLVER'):
    if action=='rev-parse': print(os.environ['GITHUB_SHA'])
    elif action=='diff': sys.stdout.write('\\0'.join(json.loads(os.environ.get('FIXTURE_PATHS','[]')))+'\\0')
    elif action=='merge-base': raise SystemExit(1 if os.getenv('FIXTURE_BAD_ANCESTRY') else 0)
    elif action=='log': print(os.getenv('FIXTURE_DIRECTIVE',''))
    else: raise SystemExit('Unexpected resolver git call')
    raise SystemExit(0)
if action=='rev-parse': print((root/'head').read_text())
elif action=='diff' and os.getenv('FIXTURE_RESTORED') and '--cached' not in args: raise SystemExit(1)
elif action=='ls-files': sys.stdout.buffer.write(bytes([0]).join(p.encode() for p in json.loads((root/'tracked.json').read_text()))+bytes([0]))
elif action=='show': sys.stdout.write((root/'candidate'/args[-1].rsplit('/',1)[-1]).read_text())
elif action=='reset':
    (root/'head').write_text(os.environ['DEPLOY_COMMIT_SHA'])
    if os.environ.get('DEPLOY_SCOPE')=='frontend-only': raise SystemExit(0)
    (app/'backend/app/main.py').write_text('candidate')
    (app/'backend/app/nested/guard.py').unlink()
    (app/'backend/app/new_feature.py').write_text('new-candidate')
    tracked=json.loads((root/'tracked.json').read_text())
    tracked.remove('backend/app/nested/guard.py');tracked.append('backend/app/new_feature.py')
    (root/'tracked.json').write_text(json.dumps(tracked))
    (app/'deploy/no-docker/scripts/run-backend.sh').write_text('candidate-launcher')
    if os.getenv('FIXTURE_CORRUPT_BACKUP'):
        backup=next(app.glob('.recovery-release-*/backend-source.tar.gz'))
        with backup.open('ab') as target: target.write(b'corrupt')
elif action not in ('diff','fetch','cat-file'): raise SystemExit('Unexpected git mutation')
""")
        self.executable(self.bin/"gh",common+"""
if '/jobs?' in args[-1]:
    jobs=[] if '/43/' in args[-1] else [{'name':'Deploy full-stack','conclusion':'success'}]
    print(json.dumps({'jobs':jobs}))
else:
    sha=args[-1].split('head_sha=',1)[1].split('&',1)[0] if 'head_sha=' in args[-1] else 'a'*40
    runs=[] if os.getenv('FIXTURE_NO_BASELINE') else [{'id':42,'event':'workflow_dispatch' if os.getenv('FIXTURE_MANUAL_BASELINE') else 'push','head_branch':'main','conclusion':'success','head_sha':sha}]
    if os.getenv('FIXTURE_HELD_RUN'): runs.insert(0,{'id':43,'event':'push','head_branch':'main','conclusion':'success','head_sha':'b'*40})
    print(json.dumps({'workflow_runs':runs}))
""")
        self.executable(self.bin/"curl",common+"""
url=args[-1]
if '/health/ready' in url:
    release=(app/'backend/app/main.py').read_text()
    if os.getenv('FIXTURE_FAIL_HEALTH') and release=='candidate': raise SystemExit(22)
    if os.getenv('FIXTURE_DELAY_HEALTH') == release:
        counter=root/('health-probes-'+release)
        count=int(counter.read_text()) if counter.exists() else 0
        counter.write_text(str(count+1))
        if count < 25: raise SystemExit(7)
    if '%{http_code}' in args: print('200',end='')
elif url.endswith('/zerodha/orders'): print('503',end='')
else: print('401',end='')
""")
        self.executable(self.bin/"flock",common+"raise SystemExit(0)\n")
        self.executable(self.bin/"readlink",common+"print('/run/investor-production-deploy.lock')\n")
        self.executable(self.bin/"sleep",common+"raise SystemExit(0)\n")
        self.executable(self.bin/"df",common+"print('Filesystem 1024-blocks Used Available Capacity Mounted');print('fixture 99999999 0 99999999 0% /')\n")

    def run_workflow(self,**environment):
        result=subprocess.run(['bash',str(self.script)],env={**self.environment,**environment},capture_output=True,text=True,timeout=30)
        driver=re.search(r'stable recovery driver retained at (\S+)',result.stderr)
        if driver:
            path=Path(driver.group(1));self.assertTrue(path.is_dir())
            self.addCleanup(shutil.rmtree,path)
        return result

    def unchanged_runtime(self):
        self.assertEqual((self.app/'backend/.env').read_text(),'env-sentinel')
        self.assertEqual((self.app/'backend/.venv/marker').read_text(),'venv-sentinel')
        commands=(self.root/'commands').read_text()
        self.assertNotIn('daemon-reload',commands);self.assertNotIn('systemctl enable',commands)
        self.assertNotRegex(commands,r'systemctl (start|restart).*celery')

    def prepare_bridge_fixture(self):
        (self.root/"gateway").touch()
        module=self.app/"backend/app/core/deployment_bridge.py"
        module.parent.mkdir(parents=True,exist_ok=True)
        module.write_text("fixture bridge isolation")
        tracked=self.root/"tracked.json"
        tracked.write_text(json.dumps(json.loads(tracked.read_text())+[module.relative_to(self.app).as_posix()]))

    def test_bridge_ready_before_canonical_stop_and_drained_after_ready(self):
        self.prepare_bridge_fixture()
        result=self.run_workflow()
        self.assertEqual(result.returncode,0,result.stderr)
        commands=(self.root/'commands').read_text()
        self.assertLess(commands.index('gateway-start'),commands.index('systemctl stop investor-backend'))
        self.assertLess(commands.index('systemctl start investor-recovery-analysis investor-backend'),commands.index('gateway-canonical'))
        self.assertLess(commands.index('gateway-canonical'),commands.index('gateway-stop'))

    def test_verified_retained_bridge_finishes_previous_recovery_only(self):
        self.prepare_bridge_fixture()
        (self.app / ".credx-deploy-read-bridge").mkdir()
        # The actual restored-checkout verifier is exercised separately on a
        # real temporary Git repository. Isolate the orchestration boundary.
        proof = self.root / "candidate/backend-recovery-artifact.py"
        proof.write_text("import sys\nassert sys.argv[1] == 'verify-restored'\nprint('a' * 40)\n")
        result = self.run_workflow(FIXTURE_RESTORED="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("RECOVERED_PREVIOUS_RELEASE", result.stderr)
        commands = (self.root / "commands").read_text()
        self.assertLess(commands.index("verify-restored"), commands.index("gateway-recover-retained"))
        self.assertNotIn("systemctl stop investor-backend", commands)
        self.assertNotIn("reset --hard", commands)
        self.assertNotIn("gateway-start", commands)
        self.assertNotIn("snapshot ", commands)
        self.unchanged_runtime()

    def test_retained_bridge_failed_recovery_blocks_new_promotion(self):
        self.prepare_bridge_fixture()
        (self.app / ".credx-deploy-read-bridge").mkdir()
        proof = self.root / "candidate/backend-recovery-artifact.py"
        proof.write_text("import sys\nassert sys.argv[1] == 'verify-restored'\nprint('a' * 40)\n")
        result = self.run_workflow(FIXTURE_RESTORED="1", FIXTURE_GATEWAY_FAIL="recover-retained")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("RECOVERED_PREVIOUS_RELEASE", result.stderr)
        commands = (self.root / "commands").read_text()
        self.assertIn("gateway-recover-retained", commands)
        self.assertNotIn("systemctl stop investor-backend", commands)
        self.assertNotIn("reset --hard", commands)
        self.unchanged_runtime()

    def test_failed_bridge_arm_never_stops_canonical(self):
        self.prepare_bridge_fixture()
        result=self.run_workflow(FIXTURE_GATEWAY_FAIL='start')
        self.assertNotEqual(result.returncode,0)
        commands=(self.root/'commands').read_text()
        self.assertIn('gateway-start',commands)
        self.assertNotIn('systemctl stop investor-backend',commands)
        self.assertNotIn('reset --hard',commands)

    def test_bridge_retained_through_failed_backend_rollback(self):
        self.prepare_bridge_fixture()
        result=self.run_workflow(FIXTURE_FAIL_HEALTH='1')
        self.assertNotEqual(result.returncode,0)
        commands=(self.root/'commands').read_text()
        self.assertLess(commands.index('gateway-bridge'),commands.rindex('systemctl stop investor-backend'))
        self.assertLess(commands.rindex('systemctl start investor-recovery-analysis investor-backend'),commands.index('gateway-canonical'))
        self.assertIn('gateway-stop',commands)
        self.assertEqual((self.app/'backend/app/main.py').read_text(),'previous')

    def test_normal_unknown_and_unreviewed_hook_block_before_checkout(self):
        for extra in ({'FIXTURE_MODE':'0'},{'FIXTURE_MODE':'unknown'},{'FIXTURE_HOOK':'1'}):
            result=self.run_workflow(**extra);self.assertNotEqual(result.returncode,0)
            self.assertEqual((self.root/'head').read_text(),'a'*40)
            self.assertEqual((self.app/'backend/app/main.py').read_text(),'previous')
            self.assertNotIn('reset --hard',(self.root/'commands').read_text())
        self.unchanged_runtime()

    def test_snapshot_failure_blocks_before_stop_or_checkout(self):
        (self.app/'backend/app/.env').write_text('fixture')
        result=self.run_workflow();self.assertNotEqual(result.returncode,0)
        commands=(self.root/'commands').read_text();self.assertNotIn('reset --hard',commands);self.assertNotIn('systemctl stop',commands)
        self.unchanged_runtime()

    def test_candidate_becomes_ready_after_fifty_seconds(self):
        result = self.run_workflow(FIXTURE_DELAY_HEALTH='candidate')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(int((self.root/'health-probes-candidate').read_text()), 26)
        self.assertEqual((self.app/'backend/app/main.py').read_text(), 'candidate')
        self.unchanged_runtime()

    def test_failed_health_restores_complete_source_and_retains_candidate(self):
        result=self.run_workflow(FIXTURE_FAIL_HEALTH='1', FIXTURE_DELAY_HEALTH='previous')
        self.assertNotEqual(result.returncode,0,result.stdout)
        self.assertIn('Backend readiness did not return HTTP 200 within 120 seconds.', result.stderr)
        self.assertGreaterEqual(int((self.root/'health-probes-previous').read_text()), 26)
        self.assertNotIn('ROLLBACK_BLOCKED', result.stderr)
        self.assertEqual((self.app/'backend/app/main.py').read_text(),'previous')
        self.assertEqual((self.app/'backend/app/nested/guard.py').read_text(),'old-guard')
        self.assertEqual((self.app/'deploy/no-docker/scripts/run-backend.sh').read_text(),'previous-launcher')
        self.assertFalse((self.app/'backend/app/new_feature.py').exists())
        self.assertTrue(list(self.app.glob('.recovery-release-*/failed-candidate-*/backend/app/new_feature.py')))
        self.assertEqual(json.loads(self.state.read_text())['investor-backend'],'active')
        self.unchanged_runtime()

    def test_invalid_signing_configuration_stops_before_source_or_service_changes(self):
        self.envfile.write_text("CREDX_RECOVERY_MODE=1\nJWT_SIGNING_KEY=invalid-fixture-key\n")
        result = self.run_workflow()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("JWT signing keys must encode", result.stderr)
        self.assertNotIn("invalid-fixture-key", result.stdout + result.stderr)
        self.assertEqual((self.root / "head").read_text(), "a" * 40)
        self.assertNotIn("systemctl stop", (self.root / "commands").read_text())

    def test_success_keeps_candidate_and_only_promotes_frontend_scope(self):
        result=self.run_workflow(DEPLOY_SCOPE='full-stack');self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual((self.app/'backend/app/main.py').read_text(),'candidate')
        commands=(self.root/'commands').read_text();self.assertIn('frontend-only-promotion',commands)
        self.assertLess(commands.index('flock '),commands.index('snapshot '))
        self.assertLess(commands.index('snapshot '),commands.index('reset --hard'))
        self.assertLess(commands.index('systemctl stop investor-backend'),commands.index('reset --hard'))
        self.unchanged_runtime()

    def test_rollback_failure_is_explicit_and_leaves_consumers_stopped(self):
        result=self.run_workflow(FIXTURE_FAIL_HEALTH='1',FIXTURE_CORRUPT_BACKUP='1');self.assertNotEqual(result.returncode,0)
        self.assertIn('ROLLBACK_BLOCKED',result.stderr)
        self.assertEqual(json.loads(self.state.read_text())['investor-backend'],'inactive')
        self.unchanged_runtime()

    def test_post_frontend_gate_restores_both_prior_frontend_and_backend(self):
        result=self.run_workflow(DEPLOY_SCOPE='full-stack',FIXTURE_FAIL_POST_FRONTEND='1')
        self.assertNotEqual(result.returncode,0,result.stdout)
        self.assertEqual((self.root/'frontend-state').read_text().strip(),'previous')
        self.assertEqual((self.app/'backend/app/main.py').read_text(),'previous')
        self.assertFalse((self.app/'backend/app/new_feature.py').exists())
        self.unchanged_runtime()

    def resolve_scope(self, paths, **overrides):
        workflow=yaml.load((REPO/'.github/workflows/deploy.yml').read_text(),Loader=yaml.BaseLoader)
        step=next(s for s in workflow['jobs']['detect-changes']['steps'] if s.get('id')=='scope')
        output=self.root/'scope-output';output.write_text('')
        env={**self.environment,'FIXTURE_RESOLVER':'1','GITHUB_SHA':'b'*40,'BEFORE_SHA':'a'*40,
             'GITHUB_EVENT_NAME':'push','GITHUB_REF':'refs/heads/main','REQUESTED_SCOPE':'auto',
             'GITHUB_REPOSITORY':'synthetic/repository','GITHUB_OUTPUT':str(output),'EXPECTED_RELEASE_SHA':'b'*40,
             'FIXTURE_PATHS':json.dumps(paths),**overrides}
        result=subprocess.run(['bash','-c',step['run']],cwd=REPO,env=env,capture_output=True,text=True,timeout=15)
        values=dict(line.split('=',1) for line in output.read_text().splitlines() if '=' in line)
        return result,values

    def assert_no_backend_operations(self):
        commands=(self.root/'commands').read_text()
        self.assertNotIn('deploy-recovery.sh',commands)
        self.assertNotIn('backend-recovery-artifact.py',commands)
        self.assertNotRegex(commands,r'systemctl (stop|start|restart).*investor-(backend|recovery|celery)')
        self.assertNotIn('snapshot ',commands)
        self.assertNotIn('alembic',commands)
        self.assertEqual((self.app/'backend/app/main.py').read_text(),'previous')
        self.assertEqual((self.app/'backend/app/nested/guard.py').read_text(),'old-guard')
        self.assertEqual(json.loads(self.state.read_text()),{'investor-backend':'active','investor-recovery-analysis':'active'})

    def test_exact_combined_diff_holds_automatically_and_manual_proof_runs_frontend_only(self):
        paths=['frontend/app/database/route.ts','frontend/app/database/[...path]/route.ts',
               'frontend/lib/databaseViewerOwner.ts','frontend/lib/databaseViewerProxy.ts',
               'frontend/lib/databaseViewerRoute.ts','frontend/next.config.ts',
               'frontend/tests/database-page-recovery.test.mjs','frontend/tests/database-viewer-owner.test.mjs',
               'docs/database-viewer-owner-boundary.md','.github/workflows/deploy.yml',
               '.github/workflows/pr-checks.yml','scripts/resolve-deploy-scope.mjs',
               'scripts/detect-deploy-scope.test.mjs','deploy/no-docker/deploy-storage-safety.test.mjs',
               'deploy/no-docker/test_contained_recovery_deployment.py']
        result,values=self.resolve_scope(paths)
        self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(values['scope'],'held')
        self.assertNotIn('systemctl ',(self.root/'commands').read_text())
        workflow=yaml.load((REPO/'.github/workflows/deploy.yml').read_text(),Loader=yaml.BaseLoader)
        self.assertIn('frontend-only',workflow['jobs']['deploy-production']['if'])
        self.assertIn('contains(',workflow['jobs']['deploy-production']['if'])
        result,values=self.resolve_scope(paths,GITHUB_EVENT_NAME='workflow_dispatch',REQUESTED_SCOPE='frontend',FIXTURE_HELD_RUN='1')
        self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(values['scope'],'frontend-only')
        self.assertEqual(values['frontend_base_sha'],'a'*40)
        result=self.run_workflow(DEPLOY_SCOPE=values['scope'],FRONTEND_BASE_SHA=values['frontend_base_sha'])
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual((self.root/'frontend-state').read_text().strip(),'candidate')
        self.assert_no_backend_operations()

    def test_successful_manual_frontend_release_is_a_valid_next_baseline(self):
        result,values=self.resolve_scope(['frontend/app/page.tsx'],GITHUB_EVENT_NAME='workflow_dispatch',REQUESTED_SCOPE='frontend',FIXTURE_MANUAL_BASELINE='1')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(values['scope'],'frontend-only');self.assertEqual(values['frontend_base_sha'],'a'*40)

    def test_frontend_failure_restores_frontend_without_backend_restore(self):
        result=self.run_workflow(DEPLOY_SCOPE='frontend-only',FIXTURE_FRONTEND_FAILURE='fingerprint')
        self.assertNotEqual(result.returncode,0)
        self.assertEqual((self.root/'frontend-state').read_text().strip(),'previous')
        self.assert_no_backend_operations()

    def test_frontend_proof_rejects_source_drift_before_checkout(self):
        result=self.run_workflow(DEPLOY_SCOPE='frontend-only',FRONTEND_BASE_SHA='c'*40)
        self.assertNotEqual(result.returncode,0)
        self.assertNotIn('reset --hard',(self.root/'commands').read_text())
        self.assert_no_backend_operations()

    def test_manual_frontend_rejects_backend_unknown_shared_and_env_changes(self):
        for path in ['backend/app/main.py','scripts/release-prod.sh','deploy/no-docker/redeploy.sh',
                     'frontend/.env.example','packages/shared/runtime.js','.github/workflows/unreviewed.yml']:
            with self.subTest(path=path):
                result,values=self.resolve_scope(['frontend/app/page.tsx',path],GITHUB_EVENT_NAME='workflow_dispatch',REQUESTED_SCOPE='frontend')
                self.assertNotEqual(result.returncode,0);self.assertNotIn('scope',values)
        self.assertNotIn('systemctl ',(self.root/'commands').read_text())

    def test_manual_frontend_requires_deployed_baseline_main_and_ancestry(self):
        for extra in [{'FIXTURE_NO_BASELINE':'1'},{'FIXTURE_BAD_ANCESTRY':'1'},{'GITHUB_REF':'refs/heads/unreviewed'},{'EXPECTED_RELEASE_SHA':'c'*40}]:
            result,values=self.resolve_scope(['frontend/app/page.tsx'],GITHUB_EVENT_NAME='workflow_dispatch',REQUESTED_SCOPE='frontend',**extra)
            self.assertNotEqual(result.returncode,0);self.assertNotIn('scope',values)
        self.assertNotIn('systemctl ',(self.root/'commands').read_text())

    def test_auto_frontend_never_broadens_without_verified_prior_deployment(self):
        for extra in [{'FIXTURE_NO_BASELINE':'1'},{'BEFORE_SHA':'0'*40}]:
            result,values=self.resolve_scope(['frontend/app/page.tsx'],**extra)
            self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(values['scope'],'held')
        self.assertNotIn('systemctl ',(self.root/'commands').read_text())

    def test_existing_backend_fullstack_and_manual_full_paths_keep_scope(self):
        for paths,extra,scope in [
            (['backend/app/main.py'],{},'backend-only'),
            (['backend/app/main.py','frontend/app/page.tsx'],{},'full-stack'),
            (['backend/app/main.py'],{'FIXTURE_NO_BASELINE':'1'},'full-stack'),
            (['frontend/app/page.tsx'],{},'frontend-only'),
            (['frontend/app/page.tsx'],{'FIXTURE_DIRECTIVE':'[deploy-scope:frontend]'},'frontend-only'),
            (['backend/app/main.py'],{'GITHUB_EVENT_NAME':'workflow_dispatch','REQUESTED_SCOPE':'backend'},'backend-only'),
            (['backend/app/main.py'],{'GITHUB_EVENT_NAME':'workflow_dispatch','REQUESTED_SCOPE':'full'},'full-stack'),
            (['backend/app/main.py'],{'GITHUB_EVENT_NAME':'workflow_dispatch','REQUESTED_SCOPE':'auto'},'full-stack'),
        ]:
            result,values=self.resolve_scope(paths,**extra)
            self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(values['scope'],scope)

    def test_actual_runtime_probe_rejects_missing_mode_activation_and_spend(self):
        probe=DRIVER.read_text().split("<<'PY'\n",1)[1].split('\nPY',1)[0]
        for values in (b'',b'CREDX_RECOVERY_MODE=1\0RECOMMENDATION_AUDIT_EXTERNAL_ENABLED=true',b'CREDX_RECOVERY_MODE=1\0RECOMMENDATION_AUDIT_DAILY_CAP_USD=1'):
            with self.subTest(values=values),patch.object(Path,'read_bytes',return_value=values),patch.object(sys,'argv',['probe','123']),patch('sys.stdout',new_callable=io.StringIO):
                with self.assertRaises(SystemExit): exec(compile(probe,'runtime-probe','exec'),{})

    def test_actual_runtime_probe_admits_only_complete_stored_pair(self):
        probe=DRIVER.read_text().split("<<'PY'\n",1)[1].split('\nPY',1)[0]
        base=b'CREDX_RECOVERY_MODE=1\0RECOMMENDATION_AUDIT_ENABLED=true'
        for values,allowed in [(base,False),(base+b'\0RECOMMENDATION_AUDIT_RECOVERY_STORED_ONLY_ENABLED=true',True),(base+b'\0RECOMMENDATION_AUDIT_RECOVERY_STORED_ONLY_ENABLED=true\0RECOMMENDATION_AUDIT_EXTERNAL_ENABLED=true',False)]:
            with self.subTest(allowed=allowed),patch.object(Path,'read_bytes',return_value=values),patch.object(sys,'argv',['probe','123']),patch('sys.stdout',new_callable=io.StringIO) as output:
                if allowed:
                    exec(compile(probe,'runtime-probe','exec'),{});self.assertEqual(output.getvalue(),'1\n')
                else:
                    with self.assertRaises(SystemExit): exec(compile(probe,'runtime-probe','exec'),{})

    def test_public_build_probe_redacts_other_keys_and_refuses_invalid_flags(self):
        template=(REPO/'deploy/no-docker/credx-ssm-deploy.yml').read_text()
        lines=template.split("<<'PY'\n",1)[1].split('                  PY',1)[0]
        probe=textwrap.dedent(lines)
        for content,expected in [('NEXTAUTH_SECRET=fixture-never-output\n','false'),('NEXT_PUBLIC_RECOMMENDATION_AUDIT_ENABLED="true"\nNEXTAUTH_SECRET=fixture-never-output','true'),('NEXT_PUBLIC_RECOMMENDATION_AUDIT_ENABLED=false','false'),('NEXT_PUBLIC_RECOMMENDATION_AUDIT_ENABLED=$(invalid)',None),('NEXT_PUBLIC_RECOMMENDATION_AUDIT_ENABLED=true\nNEXT_PUBLIC_RECOMMENDATION_AUDIT_ENABLED=false',None)]:
            with self.subTest(expected=expected),patch.object(Path,'read_text',return_value=content),patch('sys.stdout',new_callable=io.StringIO) as output:
                if expected is None:
                    with self.assertRaises(SystemExit): exec(compile(probe,'public-probe','exec'),{})
                else:
                    exec(compile(probe,'public-probe','exec'),{});self.assertEqual(output.getvalue(),'CREDX_PUBLIC_AUDIT_FLAG='+expected+'\n')
                self.assertNotIn('fixture-never-output',output.getvalue())


if __name__=='__main__': unittest.main()
