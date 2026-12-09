import { defineRailway, github, project, service } from "railway/iac";
// This repository manages only its own resources in the environment. Other
// repositories export their own partial name.
// See https://docs.railway.com/infrastructure-as-code#multi-repo-projects
export const partial = "spesometro";
export default defineRailway(() => {
  const spesometro = service("spesometro", {
    // Branch dichiarato per chiarezza: è già il default del servizio. `checkSuites`: il
    // deploy parte solo dopo i check di GitHub Actions («Wait for CI», già acceso in dashboard).
    source: github("CodeYouness/spesometro", { branch: "main", checkSuites: true }),
    build: { buildEnvironment: "V3", builder: "DOCKERFILE", dockerfilePath: "docker/Dockerfile" },
    // Dominio personalizzato (ADR 0034); il dominio generato *.up.railway.app resta attivo.
    domains: [{ domain: "spesometro.younesslijassi.com", port: 8080 }],
    healthcheck: "/health",
    healthcheckTimeout: 60,
    // Sleeping spento e riavvio ON_FAILURE sono i default di Railway: dichiararli
    // qui lascia una differenza permanente in `railway config plan`.
    deploy: { restartPolicyMaxRetries: 3 },
    replicas: { "europe-west4-drams3a": 1 },
  });

  return project("spesometro", {
    variables: { managed: false },
    resources: [spesometro],
  });
});
