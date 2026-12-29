-- Resolve the installed extension's schema and qualify function/type names
-- even when an immutable function is inlined under a different search_path.
DO $migration$
DECLARE ext_schema text;
BEGIN
 SELECT n.nspname INTO ext_schema FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='postgis';
 IF ext_schema IS NULL THEN RAISE EXCEPTION 'PostGIS extension is not installed'; END IF;
 EXECUTE format($ddl$
 CREATE OR REPLACE FUNCTION swad_geo_point(lon double precision,lat double precision) RETURNS %1$I.geography
 LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $body$
 SELECT %1$I.ST_SetSRID(%1$I.ST_MakePoint(lon,lat),4326)::%1$I.geography
 $body$;
 CREATE OR REPLACE FUNCTION swad_rest_point(profile_text text) RETURNS %1$I.geography
 LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $body$
 SELECT CASE WHEN jsonb_typeof(profile_text::jsonb#>'{coordinates,lat}')='number'
               AND jsonb_typeof(profile_text::jsonb#>'{coordinates,lng}')='number'
 THEN CASE WHEN (profile_text::jsonb#>>'{coordinates,lat}')::numeric BETWEEN -90 AND 90
             AND (profile_text::jsonb#>>'{coordinates,lng}')::numeric BETWEEN -180 AND 180
 THEN %1$I.ST_SetSRID(%1$I.ST_MakePoint((profile_text::jsonb#>>'{coordinates,lng}')::double precision,
                           (profile_text::jsonb#>>'{coordinates,lat}')::double precision),4326)::%1$I.geography END END
 $body$;
 CREATE OR REPLACE FUNCTION swad_geo_distance(a %1$I.geography,b %1$I.geography) RETURNS double precision
 LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $body$ SELECT %1$I.ST_Distance(a,b,false) $body$;
 CREATE OR REPLACE FUNCTION swad_geo_within(a %1$I.geography,b %1$I.geography,meters double precision) RETURNS boolean
 LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $body$ SELECT %1$I.ST_DWithin(a,b,meters,false) $body$;
 $ddl$,ext_schema);
END $migration$;
CREATE INDEX IF NOT EXISTS restaurants_geo_gist ON restaurants USING GIST(swad_rest_point(profile)) WHERE status='approved';
