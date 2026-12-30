/** Public web settings can be supplied at deployment time, without rebuilding an artifact.
 * Native and local development keep their original build-time Vite settings.
 */
type RuntimeConfig = {googleMapsKey?: string; publicMediaBase?: string};
export function runtimeConfig(): RuntimeConfig {
  if (typeof window === 'undefined') return {};
  return (window as Window & {__SWAD_CONFIG__?: RuntimeConfig}).__SWAD_CONFIG__ ?? {};
}
