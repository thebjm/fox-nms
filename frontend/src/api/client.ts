export interface ApiHealth {
  status: string;
  api_version: string;
  app_version: string;
}

// Relative request: same-origin /api/v1/health, proxied by Vite dev server
// to the API container with no path rewrite.
export async function getApiHealth(): Promise<ApiHealth> {
  const r = await fetch("/api/v1/health");
  if (!r.ok) {
    throw new Error(`health ${r.status}`);
  }
  return (await r.json()) as ApiHealth;
}
