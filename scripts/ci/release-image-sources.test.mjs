import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const read = (path) => readFileSync(new URL(`../../${path}`, import.meta.url), "utf8").replace(/\r\n/g, "\n");
const workflow = read(".github/workflows/build-release-images.yml");
const publishUpdate = read(".github/workflows/publish-update.yml");
const apiDockerfile = read("apps/api/Dockerfile");
const webDockerfile = read("apps/web/Dockerfile");
const postgresService = read("scripts/ci/postgres-service.sh");
const rehearsalPostgres = read("scripts/ci/pull-rehearsal-postgres.sh");
const rehearsalScript = read("scripts/ci/update-rehearsal.sh");
const programBenchmark = read("scripts/ci/program-benchmark.py");
const rehearsalBrowser = read("scripts/ci/update-lab-browser.cjs");
const updateLab = read("scripts/ci/update-lab.py");
const programLab = read("scripts/ci/update-program-lab.py");

// These immutable indexes were compared with Docker Hub and their amd64 configs.
// Update pins only with new same-source evidence; see CI_REGISTRY_SOURCE_2026-10-10.md.
const sources = {
  postgres: "public.ecr.aws/docker/library/postgres:16-alpine@sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea",
  python: "public.ecr.aws/docker/library/python:3.11-slim@sha256:e88e9763f943ec1834f992a4b51e0f24500486803e8bc534e5767af9ea65f6ce",
  node: "public.ecr.aws/docker/library/node:22.13.1-alpine@sha256:e2b39f7b64281324929257d0f8004fb6cb4bf0fdfb9aa8cedb235a766aec31da",
};

function jobFrom(source, name) {
  const marker = `\n  ${name}:\n`;
  const start = source.indexOf(marker);
  assert.notEqual(start, -1, `Missing job ${name}`);
  return source.slice(start + marker.length).split(/\n  [a-z][a-z0-9-]*:\n/, 1)[0];
}
const job = (name) => jobFrom(workflow, name);
const webFixture = jobFrom(read(".github/workflows/web-quality.yml"), "gates");
const settingsShardFixture = jobFrom(read(".github/workflows/settings-browser-shard.yml"), "matrix");
const apiFixture = jobFrom(read(".github/workflows/api-quality-shard.yml"), "suite");
const fixture = (name) => ({
  "web-quality": webFixture, "api-quality": apiFixture, "settings-quality": settingsShardFixture,
}[name] ?? job(name));
const imagePreparation = job("image-preparation");

function pinnedAction(body, action) {
  const escaped = action.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`^\\s*- uses: ${escaped}@([0-9a-f]{40})(?:\\s+# [^\\n]+)?$`, "m").exec(body);
  assert.ok(match, `Expected immutable SHA-pinned action ${action}`);
  return { index: match.index, sha: match[1] };
}

for (const name of ["api-quality", "web-quality", "settings-quality", "settings-restore"]) {
  test(`${name} starts the pinned PostgreSQL fixture with bounded official-source fallback`, () => {
    const body = fixture(name);
    assert.doesNotMatch(body, /^    services:/m);
    assert.match(body, /id: postgres\n        run: bash scripts\/ci\/postgres-service\.sh start/);
    assert.doesNotMatch(body, /^\s*timeout-minutes:/m);
    assert.match(body, /if: \$\{\{ always\(\) && steps\.postgres\.outcome == 'success' \}\}\n        run: bash scripts\/ci\/postgres-service\.sh stop/);
    const checkout = pinnedAction(body, "actions/checkout");
    const postgres = body.indexOf("run: bash scripts/ci/postgres-service.sh start");
    assert.notEqual(postgres, -1);
    assert.ok(checkout.index < postgres, "checkout must precede PostgreSQL startup");
    assert.ok(body.indexOf("postgres-service.sh start") < body.indexOf("python -m alembic upgrade head"));
  });
}

test("PostgreSQL fallback keeps the previously verified digest, health probe and ports", () => {
  const digest = sources.postgres.split("@")[1];
  assert.ok(postgresService.includes(`digest="${digest}"`));
  assert.ok(postgresService.includes('"public.ecr.aws/docker/library/postgres:16-alpine@$digest"'));
  assert.ok(postgresService.includes('"docker.io/library/postgres:16-alpine@$digest"'));
  assert.match(postgresService, /--health-cmd "pg_isready -U chat_reader -d chat_reader"/);
  assert.match(postgresService, /docker pull --platform linux\/amd64 "\$source"/);
  assert.match(postgresService, /--publish "127\.0\.0\.1:\$\{port\}:5432"/);
  for (const name of ["api-quality", "settings-quality"]) {
    const body = fixture(name);
    assert.match(body, /CI_POSTGRES_PORT: "65438"/, `${name} must use the guarded fixture port`);
    assert.match(body, /DATABASE_URL: postgresql\+psycopg:\/\/chat_reader:chat_reader_ci@127\.0\.0\.1:65438\/chat_reader(?:\n|$)/,
      `${name} must connect to the same owned fixture port`);
  }
  assert.doesNotMatch(postgresService, /docker (?:system|volume|network) prune|compose down/);
});

test("release rehearsal PostgreSQL pulls are digest-pinned and mirror-failover only", () => {
  const digest = sources.postgres.split("@")[1];
  assert.ok(rehearsalPostgres.includes(`digest='${digest}'`));
  assert.match(rehearsalPostgres, /for registry in public\.ecr\.aws\/docker\/library docker\.io\/library; do/);
  assert.match(rehearsalPostgres, /source="\$registry\/postgres:16-alpine@\$digest"/);
  assert.match(rehearsalPostgres, /if \[ "\$platform" != linux\/amd64 \]; then/);
  assert.match(rehearsalPostgres, /docker pull --platform linux\/amd64 "\$source"/);
  assert.match(rehearsalPostgres, /docker tag "\$source" postgres:16-alpine/);
  assert.doesNotMatch(rehearsalPostgres, /docker pull postgres:16-alpine(?:\s|$)/);
  assert.match(publishUpdate, /bash scripts\/ci\/pull-rehearsal-postgres\.sh\n\s+python3 scripts\/ci\/publish_update\.py program-proof/);
  assert.match(rehearsalScript, /update-lab\.py update-configuration-lab\.py rehearsal_process\.py update-lab-negative\.py update-program-lab\.py program_fixture_paths\.py update-program-negative\.py pull-rehearsal-postgres\.sh/);
  assert.match(rehearsalScript, /for file in [^\n;]*\bprogram_origins\.py; do docker cp "scripts\/ci\/\$file"/);
  assert.match(rehearsalScript, /docker exec "\$lab" sh \/lab\/source\/scripts\/ci\/pull-rehearsal-postgres\.sh/);
});

test("release browser rehearsals pin the apt-backed Playwright environment and qualify app-only updates", () => {
  assert.match(jobFrom(publishUpdate, "rehearse"), /runs-on: ubuntu-24\.04/);
  assert.match(jobFrom(publishUpdate, "program-acceptance"), /runs-on: ubuntu-24\.04/);
  assert.match(rehearsalScript, /playwright install --with-deps chromium/);
  assert.match(updateLab, /def seed_recovery_backup\(base\):/);
  assert.match(updateLab, /backup_root = LAB \/ "backups" \/ \("update-" \+ revision\[:32\]\)/);
  assert.match(updateLab, /BACKUP_DEDUPLICATE="0"/);
  assert.match(updateLab, /UPDATER_BATCH_READER="1"/);
  assert.match(updateLab, /verify_backup\.sh/);
  assert.match(updateLab, /if not configuration:\s+seed_recovery_backup\(base\)/);
  assert.match(programLab, /len\(backups\(\)\) == 1/);
  const browser = rehearsalScript.indexOf("node scripts/ci/update-lab-browser.cjs");
  const verified = rehearsalScript.indexOf("update-lab.py verify");
  const setup = rehearsalScript.indexOf("update-lab.py setup \"$sha\"");
  const programSetup = rehearsalScript.indexOf('update-lab.py setup-program "$sha"');
  const enrolled = rehearsalScript.indexOf("update-program-lab.py enroll 4\n");
  const stressEnrolled = rehearsalScript.indexOf("update-program-lab.py enroll 4352");
  const benchmark = rehearsalScript.indexOf("scripts/ci/program-benchmark.py");
  assert.ok(setup >= 0 && enrolled > setup && browser > enrolled && verified > browser);
  assert.ok(stressEnrolled > setup && benchmark > stressEnrolled);
  assert.ok(programSetup >= 0 && programSetup < stressEnrolled && benchmark < enrolled);
  assert.match(rehearsalScript, /if \[\[ \$\{3:-\} == program \]\]; then\n[^\n]*update-lab\.py setup-program "\$sha"\nelse\n[^\n]*update-lab\.py setup "\$sha"\nfi/);
  assert.match(programLab, /ensure_program_round\(lab\.LAB,\s*ids\(\)\)/);
  assert.match(rehearsalScript, /UPDATE_LAB_PROGRAM=api\+web UPDATE_LAB_CACHE=cold/);
  assert.match(programBenchmark, /UPDATE_LAB_PROGRAM=scope/);
  assert.match(rehearsalScript, /UPDATE_LAB_CONTAINER="\$lab" UPDATE_LAB_LOGIN=/);
  assert.match(rehearsalScript, /node scripts\/ci\/update-lab-browser\.cjs/);
  assert.match(updateLab, /and now == existing/);
  assert.match(updateLab, /not \(PUBLIC \/ "maintenance"\)\.exists\(\)/);
  assert.match(updateLab, /snapshot\(\) == initial\["runtime"\]/);
  assert.doesNotMatch(updateLab, /len\(now - existing\) == 2 \* expected_pairs/);
});

test("release browser rehearsal preserves the 240-second readiness bound and reports updater terminal state", () => {
  assert.match(rehearsalBrowser, /const deadline=Date\.now\(\)\+240000/);
  assert.match(rehearsalBrowser, /update preparation terminal diagnostics:/);
  assert.match(rehearsalBrowser, /prepared state without restart control:/);
  assert.match(rehearsalBrowser, /update preparation timeout diagnostics:/);
  assert.match(rehearsalBrowser, /public_timings_ms:/);
});

test("API base argument preserves the existing Python default", () => {
  assert.match(apiDockerfile, /^ARG PYTHON_BASE_IMAGE=python:3\.11-slim\nFROM \$\{PYTHON_BASE_IMAGE\} AS runtime\n/);
});

test("both Web base stages share the argument and preserve the existing Node default", () => {
  assert.match(webDockerfile, /^ARG NODE_BASE_IMAGE=node:22\.13\.1-alpine\nFROM \$\{NODE_BASE_IMAGE\} AS dependencies\n/);
  assert.deepEqual([...webDockerfile.matchAll(/^FROM (.+)$/gm)].map((match) => match[1]), [
    "${NODE_BASE_IMAGE} AS dependencies", "dependencies AS builder", "${NODE_BASE_IMAGE} AS runtime",
  ]);
});

for (const [argument, source] of [["PYTHON_BASE_IMAGE", sources.python], ["NODE_BASE_IMAGE", sources.node]]) {
  test(`CI passes the verified ${argument} pin to docker build`, () => {
    for (const build of [imagePreparation, job("build-images")]) {
      assert.ok(build.includes(`      ${argument}: ${source}\n`));
      assert.ok(build.includes(`--build-arg ${argument}="\$\{${argument}\}"`));
    }
  });
}

test("builder setup uses Docker's built-in driver without a BuildKit container pull", () => {
  const build = imagePreparation;
  pinnedAction(build, "docker/setup-buildx-action");
  assert.match(build, /- uses: docker\/setup-buildx-action@[0-9a-f]{40}(?:\s+# [^\n]+)?\n        with:\n          driver: docker(?:\n|$)/);
});

test("both image builds explicitly select the accepted Linux amd64 platform", () => {
  for (const body of [imagePreparation, job("build-images")]) {
    assert.equal([...body.matchAll(/--platform linux\/amd64/g)].length, 2);
  }
});

test("the registry source contract runs as an additive CI check", () => {
  assert.match(webFixture, /run: node --test scripts\/ci\/release-image-sources\.test\.mjs scripts\/ci\/postgres-service\.test\.mjs scripts\/ci\/image-base-sources\.test\.mjs(?:\n|$)/);
});

test("both pinned bases are prepared before building without retrying application builds", () => {
  const build = imagePreparation;
  const preparation = build.indexOf("run: bash scripts/ci/image-base-sources.sh");
  assert.match(build, /- name: Prepare pinned image bases with official-source fallback\n        run: bash scripts\/ci\/image-base-sources\.sh/);
  assert.ok(preparation < build.indexOf("- name: Build API and worker image"));
  assert.ok(preparation < build.indexOf("- name: Build Web image"));
  assert.equal([...build.matchAll(/^          docker build \\/gm)].length, 2);
});

test("the complete API suite stays PostgreSQL-enabled and diagnosable with platform-default CI timing", () => {
  assert.match(apiFixture, /- name: API full suite\n        env:\n/);
  assert.doesNotMatch(apiFixture, /^\s*timeout-minutes:/m);
  assert.match(apiFixture, /SETTINGS_POSTGRES_INTEGRATION: "1"/);
  assert.match(apiFixture, /cd apps\/api\n.*\n            pytest -vv --capture=tee-sys -o faulthandler_timeout=120 -p api_shard_plugin/);
  assert.match(apiFixture, /--ci-shard="\$CI_QUALITY_SHARD"/);
  assert.match(apiFixture, /--junitxml="\$RUNNER_TEMP\/api-junit\.xml"/);
});

test("restore checks reuse matching clients from the owned pinned database, not runner apt packages", () => {
  assert.doesNotMatch(apiFixture, /apt-get install[^\n]*postgresql-client/);
  const clients = read("apps/api/tests/postgres_backup_tools.py");
  assert.match(clients, /chat-reader-ci-postgres-\{run\}-\{attempt\}-\{job\}/);
  assert.match(clients, /"docker", "exec", "-i"/);
  for (const path of ["test_backup_housekeeping.py", "test_backup_restore_drill_postgres.py"]) {
    assert.match(read(`apps/api/tests/${path}`), /from postgres_backup_tools import backup_clients/);
  }
});

test("release requires a real constrained worker, no swap and independently checked evidence", () => {
  const build = imagePreparation, inspector = job("inspect-release-artifact");
  assert.match(build, /run: python3 scripts\/ci\/small-import-memory-gate\.py/);
  assert.ok(build.indexOf("Build API and worker image") < build.indexOf("small-import-memory-gate.py"));
  assert.ok(build.indexOf("small-import-memory-gate.py") < build.indexOf("Package non-deployable exact tested candidate"));
  const gate = read("scripts/ci/small-import-memory-gate.py");
  assert.match(gate, /"--memory=320m", "--memory-swap=320m"/);
  assert.match(gate, /"app\.workers\.import_worker"/);
  assert.match(gate, /delta > 64 \* MIB/);
  assert.doesNotMatch(gate, /monkeypatch\.|patch\.object|docker system prune|docker volume prune/);
  assert.match(inspector, /\.real_sensor == true/);
  assert.match(inspector, /\.verified_asset_hashes == 14/);
  assert.match(inspector, /\.workspace_peak_delta_bytes <= 67108864/);
});

test("bounded large ZIP memory evidence is additive and pinned to the exact release image", () => {
  const build = imagePreparation, inspector = job("inspect-release-artifact");
  assert.match(build, /run: python3 scripts\/ci\/bounded-import-memory-gate\.py/);
  assert.ok(build.indexOf("small-import-memory-gate.py") < build.indexOf("bounded-import-memory-gate.py"));
  assert.ok(build.indexOf("bounded-import-memory-gate.py") < build.indexOf("Package non-deployable exact tested candidate"));
  assert.match(inspector, /bounded-zip-memory\.json/);
  assert.match(inspector, /\.draft_format == 2/);
  assert.match(inspector, /all\(\.cases\[\];/);
  const script = read("scripts/ci/bounded-import-memory-gate.py");
  assert.match(script, /\("assets100", 320\)/);
  assert.match(script, /\("assets500", 640\)/);
  assert.match(script, /\("long", 320\)/);
  assert.doesNotMatch(script, /continue.on.error|monkeypatch|patch\.object/);
});

test("reading capacity comparison is additive and required before release images", () => {
  assert.match(job("reading-performance-comparison"), /uses: \.\/\.github\/workflows\/reading-performance\.yml/);
  assert.match(job("build-images"), /needs: \[api-quality, web-quality, settings-quality, reading-performance-comparison, image-preparation\]/);
  assert.match(job("build-images"), /needs\.reading-performance-comparison\.result == 'success'/);
  const comparison = read(".github/workflows/reading-performance.yml");
  assert.match(comparison, /for phase in baseline candidate; do/);
  assert.match(comparison, /baseline=43a714f2c13f6e6573eb02916c8ff8f78dd2d82e/);
  assert.match(comparison, /candidate="\$\{\{ github\.sha \}\}"/);
  assert.match(comparison, /cp "\$RUNNER_TEMP\/reading-comparison\/harness\.ts" apps\/web\/e2e\/reader-capacity\.spec\.ts/);
  assert.match(comparison, /candidate_failed=0/);
  assert.match(comparison, /if \[ "\$phase" = candidate \]; then candidate_failed=1; fi/);
  assert.match(comparison, /exit "\$candidate_failed"/);
  assert.doesNotMatch(comparison, /continue-on-error/);
});

for (const [name, prefix] of [["web-quality", "release-a-quality-evidence"], ["settings-quality", "settings-quality-evidence"]]) {
  test(`${name} preserves separate evidence for each retry attempt`, () => {
    assert.ok(job(name).includes(`name: ${prefix}-\${{ github.sha }}-\${{ github.run_attempt }}`));
    assert.doesNotMatch(job(name), /overwrite:\s*true/);
  });
}

for (const [family, file, count] of [["api", "api-quality-shard.yml", 4], ["web", "web-quality.yml", 3], ["settings", "settings-browser-shard.yml", 4]]) {
  test(`${family} runs all fixed shards on separate reusable runners without cross-quality dependencies`, () => {
    for (let index = 1; index <= count; index++) {
      const body = job(`${family}-quality-shard-${index}`);
      assert.match(body, /^    if: \$\{\{ inputs\.quality_source_run_id == '' \}\}\n/);
      assert.ok(body.includes(`    uses: ./.github/workflows/${file}\n    with:\n      shard: ${index}\n`));
      assert.doesNotMatch(body, /^    (?:needs|runs-on|strategy):/m);
    }
  });
}

test("each Settings shard retains its own pinned fixture, client port, migration and shutdown", () => {
  pinnedAction(settingsShardFixture, "actions/checkout");
  assert.match(settingsShardFixture, /CI_POSTGRES_PORT: "65438"/);
  assert.match(settingsShardFixture, /DATABASE_URL: postgresql\+psycopg:\/\/chat_reader:chat_reader_ci@127\.0\.0\.1:65438\/chat_reader(?:\n|$)/);
  assert.match(settingsShardFixture, /id: postgres\n        run: bash scripts\/ci\/postgres-service\.sh start/);
  assert.ok(settingsShardFixture.indexOf("postgres-service.sh start") < settingsShardFixture.indexOf("python -m alembic upgrade head"));
  assert.match(settingsShardFixture, /if: \$\{\{ always\(\) && steps\.postgres\.outcome == 'success' \}\}\n        run: bash scripts\/ci\/postgres-service\.sh stop/);
  assert.doesNotMatch(settingsShardFixture, /^\s*(?:services|timeout-minutes|continue-on-error):/m);
});
