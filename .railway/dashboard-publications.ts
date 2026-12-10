import { defineRailway, github, project, service } from "railway/iac";

// Apply this partial independently of the settlement services.
export const partial = "reporting-dashboard-publications";

export default defineRailway(() => project("settlement-cycle-data", {
  variables: { managed: false },
  resources: [service("settle-reporting-dashboard", {
    source: github("soterlabs/settlement-cycle", { branch: "main", checkSuites: false }),
    replicas: { "us-west2": 1 },
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile", buildCommand: 'pip install -e ".[api]"' },
    deploy: {
      startCommand: "python -m settle.revenue.dashboard_publication_job --watch",
      restartPolicyType: "ON_FAILURE",
    },
    env: { DATABASE_URL: "${{Postgres.DATABASE_URL}}" },
  })],
}));
