import http from 'k6/http';
import { check, sleep } from 'k6';
// Deliberately small, read-only starting probe, not a scale certification.
const base = __ENV.SWAD_STAGING_URL;
if (!base || !/^https:\/\/(api[-.]stage|api[-.]staging|staging-api)[a-z0-9.-]+$/.test(base))
  throw new Error('Provide explicitly named https staging API origin in SWAD_STAGING_URL');
export const options = { vus: 5, duration: '60s',
  thresholds: { http_req_failed: ['rate<0.01'], http_req_duration: ['p(95)<750'] } };
export default function () {
  const r = http.get(base + '/ready');
  check(r, {'ready': x => x.status === 200});
  sleep(1);
}
