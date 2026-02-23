-- Backfill area_km2 from PostGIS geometry (EPSG:3035, metric)
UPDATE dri.regions
SET area_km2 = ST_Area(ST_Transform(geom, 3035)) / 1000000.0
WHERE level = 'kreis'
  AND geom IS NOT NULL
  AND area_km2 IS NULL;

-- Backfill population from density x area
UPDATE dri.regions r
SET population = ROUND(
    (SELECT o.value
     FROM dri.observations o
     JOIN dri.indicators i ON i.id = o.indicator_id
     WHERE i.indicator_key = 'inkar_population_density'
       AND o.region_id = r.id
     ORDER BY o.observed_date DESC
     LIMIT 1) * r.area_km2
)::integer
WHERE r.level = 'kreis'
  AND r.area_km2 IS NOT NULL
  AND r.population IS NULL;

-- Verify Köln and spot-check coverage
SELECT ags_code, name,
       ROUND(area_km2::numeric, 1)   AS area_km2,
       population,
       ROUND((population / area_km2)::numeric, 0) AS density_check
FROM dri.regions
WHERE ags_code = '05315';

SELECT COUNT(*) FILTER (WHERE area_km2 IS NOT NULL) AS kreise_with_area,
       COUNT(*) FILTER (WHERE population IS NOT NULL) AS kreise_with_pop,
       COUNT(*) AS kreise_total
FROM dri.regions
WHERE level = 'kreis';
