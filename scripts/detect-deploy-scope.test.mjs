import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdtemp, readFile, symlink } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";

import {
  classifyDeploymentScope,
  combineDeploymentScopes,
} from "./detect-deploy-scope.mjs";

import { resolveReleaseScope } from "./resolve-deploy-scope.mjs";

const execFileAsync = promisify(execFile);
const scopeScript = fileURLToPath(
  new URL("./detect-deploy-scope.mjs", import.meta.url),
);
const deployWorkflow = await readFile(
  new URL("../.github/workflows/deploy.yml", import.meta.url),
  "utf8",
);
const recoveryWorkflow = await readFile(
  new URL("../.github/workflows/production-disk-recovery.yml", import.meta.url),
  "utf8",
);

test("classifies changes confined to frontend as frontend-only", () => {
  assert.equal(
    classifyDeploymentScope([
      "frontend/app/page.tsx",
      "frontend/package-lock.json",
      "frontend/tests/example.test.mjs",
    ]),
    "frontend-only",
  );
});

test("classifies changes confined to backend as backend-only", () => {
  assert.equal(
    classifyDeploymentScope([
      "backend/app/main.py",
      "backend/tests/test_health_ready.py",
    ]),
    "backend-only",
  );
});

test("classifies combined frontend and backend changes as full-stack", () => {
  assert.equal(
    classifyDeploymentScope([
      "frontend/app/page.tsx",
      "backend/app/main.py",
    ]),
    "full-stack",
  );
});

test("classifies deployment, workflow, script, and env template changes as full-stack", () => {
  for (const path of [
    ".github/workflows/deploy.yml",
    "deploy/no-docker/redeploy.sh",
    "scripts/release-prod.sh",
    ".env.prod.example",
    "deploy/no-docker/frontend.env.example",
  ]) {
    assert.equal(classifyDeploymentScope([path]), "full-stack", path);
  }
});

test("does not deploy documentation-only changes", () => {
  assert.equal(
    classifyDeploymentScope(["README.md", "docs/production-deploy.md"]),
    "none",
  );
});

test("unknown and newly introduced shared paths fail closed to full-stack", () => {
  for (const path of [
    "packages/shared-auth/package.json",
    "next.config.shared.mjs",
    "config/runtime.json",
    "new-root-tool.ts",
  ]) {
    assert.equal(classifyDeploymentScope([path]), "full-stack", path);
  }
});

test("normalizes duplicate and platform-style paths", () => {
  assert.equal(
    classifyDeploymentScope([
      "./frontend/app/page.tsx",
      "frontend\\app\\page.tsx",
    ]),
    "frontend-only",
  );
});

test("combines an explicit release scope without masking detected changes", () => {
  assert.equal(
    combineDeploymentScopes("frontend-only", "backend-only"),
    "full-stack",
  );
  assert.equal(
    combineDeploymentScopes("backend-only", "backend-only"),
    "backend-only",
  );
  assert.equal(combineDeploymentScopes("none", "frontend-only"), "frontend-only");
  assert.equal(combineDeploymentScopes("full-stack", "frontend-only"), "full-stack");
});

test("rejects unknown deployment scopes", () => {
  assert.throws(
    () => combineDeploymentScopes("frontend-only", "surprise"),
    /Cannot combine deployment scopes/,
  );
});

test("scope CLI executes through a symlinked workspace path", async () => {
  const testRoot = await mkdtemp(
    path.join(tmpdir(), "deploy-scope-cli-symlink-"),
  );
  const scopeLink = path.join(testRoot, "detect-deploy-scope.mjs");
  await symlink(scopeScript, scopeLink);

  const { stdout } = await execFileAsync(process.execPath, [
    scopeLink,
    "--combine",
    "frontend-only",
    "backend-only",
  ]);
  assert.equal(stdout.trim(), "full-stack");
});

test("production deployment remains cancellable while optional build jobs may skip", () => {
  assert.match(
    deployWorkflow,
    /if: >-\n\s+!cancelled\(\) &&\n\s+needs\.detect-changes\.result == 'success'/,
  );
  assert.doesNotMatch(
    deployWorkflow,
    /if: >-\n\s+always\(\) &&\n\s+needs\.detect-changes\.result == 'success'/,
  );
});

test("scope resolution is delegated to the executable fail-closed resolver", () => {
  assert.match(deployWorkflow, /node scripts\/resolve-deploy-scope.mjs/);
  assert.match(deployWorkflow, /frontend_base_sha: \$\{\{ steps.scope.outputs.frontend_base_sha \}\}/);
});

test("deploy and recovery use independent queues plus one production host lock", async () => {
  assert.match(deployWorkflow, /group:.*\(inputs\.scope == 'verify' \|\| inputs\.scope == 'diagnose-host'\) && 'production-deploy-verification' \|\| 'production-deploy'/);
  assert.match(recoveryWorkflow, /group: production-recovery/);
  const productionDriver = await readFile(new URL("../deploy/no-docker/production-deploy.sh", import.meta.url), "utf8");
  for (const driver of [productionDriver, recoveryWorkflow]) {
    assert.match(driver, /DEPLOY_LOCK_FILE=['"]?\/run\/investor-production-deploy\.lock/);
    assert.match(driver, /\bflock\b/);
  }
});

test("manual deployment enforces an explicitly reviewed SHA", () => {
  const sha = "1".repeat(40);
  const io = { git: () => sha };
  const input = { event: "workflow_dispatch", ref: "refs/heads/main", sha, requestedScope: "full" };
  assert.throws(() => resolveReleaseScope({ ...input, expectedSha: "2".repeat(40) }, io), /exact reviewed SHA/);
  assert.equal(resolveReleaseScope({ ...input, expectedSha: sha }, io).scope, "full-stack");
  assert.equal(resolveReleaseScope(input, io).scope, "full-stack");
});

test("production build and install use environment-scoped OIDC and Systems Manager", () => {
  const [, jobs] = deployWorkflow.split("  build-frontend:");
  const [build, deploy] = jobs.split("  deploy-production:");
  for (const job of [build, deploy]) {
    assert.match(job, /environment: credx-production/);
    assert.match(job, /id-token: write/);
    assert.match(job, /configure-aws-credentials@[a-f0-9]{40}/);
  }
  assert.match(build, /wait-for-ssm-command\.sh CredXReadPublicBuildFlag/);
  assert.match(deploy, /wait-for-ssm-command\.sh CredXDeployRelease/);
  assert.doesNotMatch(deployWorkflow, /appleboy\/|runner_ssh_window|secrets\.EC2_SSH_KEY/);
});


test("failed-release diagnostics and handoff orchestration must not auto-promote runtime", () => {
  const sha = "1".repeat(40), before = "2".repeat(40);
  const input = { sha, before, event: "push", ref: "refs/heads/main", repository: "fixture/repo" };
  for (const filename of ["scripts/ssm-deploy-failure.py", "scripts/test_ssm_deploy_failure.py",
      "deploy/no-docker/frontend-handoff.py", "deploy/no-docker/test_frontend_handoff.py",
      "deploy/no-docker/deploy-recovery.sh", "deploy/no-docker/recovery-gateway.py", "deploy/no-docker/test_recovery_gateway.py",
      "scripts/ssm-host-diagnostics.py", "scripts/test_ssm_host_diagnostics.py"]) {
    const io = {git: args => args[0] === "rev-parse" ? sha : filename + "\0",
                api: () => {throw new Error("Must hold before API or runtime dispatch");}};
    assert.equal(resolveReleaseScope(input, io).scope, "held");
  }
});

test("dedicated host diagnostics cannot dispatch build or runtime promotion", () => {
  assert.match(deployWorkflow, /if: inputs\.scope != 'verify' && inputs\.scope != 'diagnose-host'/);
  const [, job] = deployWorkflow.split("  diagnose-host:");
  assert.match(job, /!cancelled\(\) && github\.ref == 'refs\/heads\/main'/);
  assert.match(job, /github\.event_name == 'workflow_dispatch' && inputs\.scope == 'diagnose-host'/);
  assert.match(job, /needs\.deploy-production\.result == 'failure' && vars\.CREDX_HOST_DIAGNOSTICS_ENABLED == 'true'/);
  assert.match(job, /wait-for-ssm-command\.sh CredXReadHostDiagnostics "\$INSTANCE_ID" '\{\}' 90/);
  assert.match(job, /python3 scripts\/ssm-host-diagnostics\.py/);
  assert.doesNotMatch(job, /CredXDeployRelease|s3 cp|ssh|systemctl|aws ssm send-command|CloudFormation/);
  assert.throws(() => resolveReleaseScope({event:"workflow_dispatch", ref:"refs/heads/main", sha:"1".repeat(40),
    requestedScope:"diagnose-host"}, {git:() => "1".repeat(40)}), /Unknown manual scope/);
});
