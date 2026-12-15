import { defineRailway, github, postgres, preserve, project, service, volume } from "railway/iac";

/**
 * settlement-cycle-data — Railway project (Infrastructure as Code).
 *
 * Postgres is the store shared by the monthly pipeline's cache layer and the
 * daily pipeline (docs/PRD_daily_pipeline_api.md). Two services deploy from
 * this repo with the same image (`pip install -e ".[api]"`):
 *
 *   settle-api   read-only FastAPI (settle.api.app), /healthz health check
 *   settle-cron  scripts/cron.py, hourly at :17 — extends the SBE history to
 *                the finalized head and persists it under a run
 *
 * Secrets are `preserve()`d: values live in Railway, never in source.
 * `railway config plan` previews, `railway config apply` applies.
 */
export default defineRailway(() => {
  const settlementCycle = github("soterlabs/settlement-cycle", { branch: "main", checkSuites: false });

  const Postgres = postgres("Postgres", { region: "us-west2" });
  Postgres.networking = { privateNetworkEndpoint: "postgres", tcpProxies: { "5432": {} } };
  const postgresVolume = volume("postgres-volume", { alerts: { usage: { "100": {}, "80": {}, "95": {} } }, allowOnlineResize: true, region: "us-west2", sizeMB: 50000 });

  // One explicit image for both services (see Dockerfile) — Nixpacks put the
  // `api` extra outside its runtime venv.
  const build = { builder: "DOCKERFILE" as const, dockerfilePath: "Dockerfile", buildCommand: 'pip install -e ".[api]"' };

  const settleApi = service("settle-api", {
    source: github("soterlabs/settlement-cycle", { branch: "main", checkSuites: true }),
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      // sh -c: with the Dockerfile builder the command is not shell-expanded, so $PORT needs a shell.
      startCommand: 'sh -c "python -m uvicorn settle.api.app:app --host 0.0.0.0 --port ${PORT:-8000}"',
      healthcheckPath: "/healthz",
      healthcheckTimeout: 120,
      restartPolicyMaxRetries: 5,
    },
    env: {
      API_CORS_ORIGINS: preserve(), DATABASE_URL: preserve(), LOG_LEVEL: preserve(),
      SETTLE_APPROVED_DASHBOARD: preserve(),
    },
  });

  const settleCron = service("settle-cron", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python scripts/cron.py --tasks tmf",
      // Hourly, off the top of the hour: the engine kicks roughly once an hour,
      // and :00 is where every other Railway cron piles up.
      cronSchedule: "17 * * * *",
      restartPolicyType: "NEVER",
    },
    env: { DATABASE_URL: preserve(), ENVIO_API_TOKEN: preserve(), ETH_RPC: preserve(), LOG_LEVEL: preserve() },
  });

  // Each prime has its own daily process and six-hour watchdog. A slow provider
  // or historical gap for one prime must not consume another prime's budget.
  // Retain this service as Grove's worker and as the provider-secret owner.
  const revenueDaily = service("settle-revenue-daily", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python -m settle.revenue.worker --prime grove --require-views",
      cronSchedule: "17 20 * * *",
      restartPolicyType: "NEVER", // bounded retries are recorded by the worker
    },
    env: {
      DATABASE_URL: "${{Postgres.DATABASE_URL}}",
      ENVIO_API_TOKEN: preserve(), ETH_RPC: preserve(), BASE_RPC: preserve(),
      ARBITRUM_RPC: preserve(), OPTIMISM_RPC: preserve(), UNICHAIN_RPC: preserve(),
      AVALANCHE_C_RPC: preserve(), PLUME_RPC: preserve(), MONAD_RPC: preserve(),
      ROBINHOOD_RPC: preserve(), PLASMA_RPC: preserve(), SETTLE_REQUIRE_POSTGRES: "1",
      SETTLE_INPUT_REVISION: "0", REVENUE_START_DATE: preserve(),
    },
  });

  const revenuePrimes = ["spark", "obex", "keel", "skybase", "osero"].map((prime) =>
    service(`settle-revenue-${prime}`, {
      source: settlementCycle,
      replicas: { "us-west2": 1 },
      build,
      deploy: {
        startCommand: `python -m settle.revenue.worker --prime ${prime} --require-views`,
        cronSchedule: "17 20 * * *",
        restartPolicyType: "NEVER",
      },
      // Reference the existing provider settings, without copying credentials
      // into source or creating five independently maintained secret sets.
      env: {
        DATABASE_URL: "${{Postgres.DATABASE_URL}}",
        ...Object.fromEntries([
          "ENVIO_API_TOKEN", "ETH_RPC", "BASE_RPC", "ARBITRUM_RPC", "OPTIMISM_RPC",
          "UNICHAIN_RPC", "AVALANCHE_C_RPC", "PLUME_RPC", "MONAD_RPC", "ROBINHOOD_RPC", "PLASMA_RPC",
          "SETTLE_INPUT_REVISION", "REVENUE_START_DATE",
        ].map((name) => [name, `\${{settle-revenue-daily.${name}}}`])),
        SETTLE_REQUIRE_POSTGRES: "1",
      },
    })
  );

  // Reads retained revenue results only; catches older backfills/corrections
  // independently of the slower source worker. No provider credentials needed.
  const financialReporting = service("settle-reporting-financial", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python -m settle.revenue.financial_backfill --from 2026-01-01",
      cronSchedule: "35 * * * *",
      restartPolicyType: "NEVER", // failed runs are retried by the next hourly tick
    },
    env: { DATABASE_URL: "${{Postgres.DATABASE_URL}}" },
  });

  // Reporting-only monthly components: independent of MSC and raw daily jobs.
  const sparkReporting = service("settle-reporting-spark", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python -m settle.revenue.spark_reporting_job",
      cronSchedule: "45 20 * * *",
      restartPolicyType: "NEVER",
    },
    env: {
      DATABASE_URL: "${{Postgres.DATABASE_URL}}",
      ...Object.fromEntries([
        "ENVIO_API_TOKEN", "ETH_RPC", "BASE_RPC", "ARBITRUM_RPC",
        "OPTIMISM_RPC", "UNICHAIN_RPC", "AVALANCHE_C_RPC", "ROBINHOOD_RPC", "PLASMA_RPC",
      ].map((name) => [name, `\${{settle-revenue-spark.${name}}}`])),
      SETTLE_REQUIRE_POSTGRES: "1", SPARK_REPORTING_REVIEW_ENABLED: "1",
      // Set in production by the balance-sheet rollout; declared so applies keep it.
      SPARK_BALANCE_SHEET_ENABLED: preserve(),
    },
  });

  // Independent cash-flow source publication. Never invokes settlement replay.
  const cashFlowReporting = service("settle-reporting-cash-flow", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python -m settle.revenue.cash_flow.job",
      cronSchedule: "15 22 * * *",
      restartPolicyType: "NEVER",
    },
    env: {
      DATABASE_URL: "${{Postgres.DATABASE_URL}}",
      ...Object.fromEntries([
        "ENVIO_API_TOKEN", "ETH_RPC", "BASE_RPC", "ARBITRUM_RPC",
        "OPTIMISM_RPC", "UNICHAIN_RPC", "AVALANCHE_C_RPC", "ROBINHOOD_RPC", "PLASMA_RPC",
      ].map((name) => [name, `\${{settle-revenue-spark.${name}}}`])),
      SETTLE_REQUIRE_POSTGRES: "1", SPARK_REPORTING_REVIEW_ENABLED: "1",
    },
  });

  const providerEnv = {
    DATABASE_URL: "${{Postgres.DATABASE_URL}}",
    ...Object.fromEntries([
      "ENVIO_API_TOKEN", "ETH_RPC", "BASE_RPC", "ARBITRUM_RPC", "OPTIMISM_RPC",
      "UNICHAIN_RPC", "AVALANCHE_C_RPC", "PLUME_RPC", "MONAD_RPC", "ROBINHOOD_RPC", "PLASMA_RPC",
      "SETTLE_INPUT_REVISION", "REVENUE_START_DATE",
    ].map((name) => [name, `\${{settle-revenue-daily.${name}}}`])),
    SETTLE_REQUIRE_POSTGRES: "1",
  };

  // Nightly, after the 20:17 per-prime workers: retries daily cutoffs of the
  // last 14 days that are missing or whose latest attempt failed/was abandoned,
  // then runs manual replay requests (scripts/request_revenue_replay.py).
  // Published days are never recomputed automatically. One cutoff per prime
  // lock, never started 16:00-21:00 UTC (settle.revenue.replay).
  const revenueCatchup = service("settle-revenue-catchup", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python scripts/revenue_catchup.py",
      cronSchedule: "0 23 * * *",
      restartPolicyType: "NEVER",
    },
    env: { ...providerEnv, CATCHUP_DAYS: "14", CATCHUP_TIMEOUT_SECONDS: "54000" },
  });

  // Monthly allocation yields, computed and published without a human step
  // once a month's close (reconciliation/<month>/finalization.json and the
  // monthly-allocation-controls copies) is on main. Already-published months
  // are skipped; publication requires scripts/verify_allocation_preview.py to
  // pass. Capture checkpoints live on the volume so a restart resumes.
  const yieldsWork = volume("allocation-yields-work", { region: "us-west2", sizeMB: 20000, allowOnlineResize: true });
  const allocationYields = service("settle-allocation-yields", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python scripts/allocation_yields_job.py",
      cronSchedule: "30 6 * * *",
      restartPolicyType: "NEVER",
    },
    volumeMounts: { "/work": yieldsWork },
    // Spark October 2026 is captured outside this job; automation starts with November.
    env: { ...providerEnv, YIELDS_WORK_DIR: "/work", YIELDS_FIRST_MONTH: "2026-11",
           YIELDS_TIMEOUT_SECONDS: "82800" },
  });

  // Frozen Grove income/expenses, event cash flow and closing balance sheet.
  // Independent of MSC; MTD and cached month ends refresh hourly; missing history recovers automatically.
  const groveReporting = service("settle-reporting-grove", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python -m settle.revenue.entity.job --prime grove",
      cronSchedule: "25 * * * *",
      restartPolicyType: "NEVER",
    },
    env: {
      DATABASE_URL: "${{Postgres.DATABASE_URL}}",
      ...Object.fromEntries([
        "ENVIO_API_TOKEN", "ETH_RPC", "BASE_RPC", "AVALANCHE_C_RPC", "PLUME_RPC", "MONAD_RPC",
      ].map((name) => [name, `\${{settle-revenue-daily.${name}}}`])),
      SETTLE_REQUIRE_POSTGRES: "1",
    },
  });

  const skybaseReporting = service("settle-reporting-skybase", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python -m settle.revenue.entity.job --prime skybase",
      cronSchedule: "30 * * * *",
      restartPolicyType: "NEVER",
    },
    env: {
      DATABASE_URL: "${{Postgres.DATABASE_URL}}",
      ENVIO_API_TOKEN: "${{settle-revenue-daily.ENVIO_API_TOKEN}}",
      ETH_RPC: "${{settle-revenue-daily.ETH_RPC}}",
      SETTLE_REQUIRE_POSTGRES: "1",
    },
  });
  const keelReporting = service("settle-reporting-keel", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python -m settle.revenue.entity.job --prime keel",
      cronSchedule: "40 * * * *",
      restartPolicyType: "NEVER",
    },
    env: {
      DATABASE_URL: "${{Postgres.DATABASE_URL}}",
      ENVIO_API_TOKEN: "${{settle-revenue-daily.ENVIO_API_TOKEN}}",
      ETH_RPC: "${{settle-revenue-daily.ETH_RPC}}",
      SETTLE_REQUIRE_POSTGRES: "1",
    },
  });
  const oseroReporting = service("settle-reporting-osero", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python -m settle.revenue.entity.job --prime osero",
      cronSchedule: "50 * * * *",
      restartPolicyType: "NEVER",
    },
    env: {
      DATABASE_URL: "${{Postgres.DATABASE_URL}}",
      ENVIO_API_TOKEN: "${{settle-revenue-daily.ENVIO_API_TOKEN}}",
      ETH_RPC: "${{settle-revenue-daily.ETH_RPC}}",
      BASE_RPC: "${{settle-revenue-daily.BASE_RPC}}",
      SETTLE_REQUIRE_POSTGRES: "1",
    },
  });

  const obexReporting = service("settle-reporting-obex", {
    source: settlementCycle,
    replicas: { "us-west2": 1 },
    build,
    deploy: {
      startCommand: "python -m settle.revenue.entity.job --prime obex",
      cronSchedule: "55 * * * *",
      restartPolicyType: "NEVER",
    },
    env: {
      DATABASE_URL: "${{Postgres.DATABASE_URL}}",
      ENVIO_API_TOKEN: "${{settle-revenue-daily.ENVIO_API_TOKEN}}",
      ETH_RPC: "${{settle-revenue-daily.ETH_RPC}}",
      SETTLE_REQUIRE_POSTGRES: "1",
    },
  });

  return project("settlement-cycle-data", {
    resources: [settleApi, Postgres, settleCron, revenueDaily, ...revenuePrimes, financialReporting, sparkReporting, cashFlowReporting, revenueCatchup, allocationYields, groveReporting, skybaseReporting, keelReporting, oseroReporting, obexReporting, postgresVolume, yieldsWork],
  });
});
