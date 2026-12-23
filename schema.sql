-- Tables of the benchmark, in DuckDB. All rows are synthetic.
-- The column layout follows the public documentation of the TomTom Traffic Stats and Traffic Volumes samples. The types are ours.
-- Speeds are in km/h and lengths in meters.

CREATE TABLE segments (            -- one row per directional road segment
  dseg_id BIGINT,                  -- directional segment id, the key to hourly_stats
  segment_id BIGINT,               -- older segment id, used before 2023
  new_segment_id VARCHAR,
  frc INTEGER,                     -- functional road class: 0 is motorway, 7 is a minor local road
  speed_limit_kph DOUBLE,          -- posted speed limit, use it only where has_verified_speed is true
  has_verified_speed BOOLEAN,
  street_name VARCHAR,             -- may be null
  length_m DOUBLE,
  form_of_way VARCHAR,
  has_hov_lane BOOLEAN,
  bearing_deg INTEGER,             -- direction of travel: 0 is north, 90 is east
  is_navigable BOOLEAN,
  is_under_construction BOOLEAN,
  has_restricted_access BOOLEAN,
  geometry_wkt VARCHAR,            -- WGS84 LineString
  min_lon DOUBLE, min_lat DOUBLE, max_lon DOUBLE, max_lat DOUBLE,
  h3_r9 VARCHAR,                   -- H3 cell of the segment center, resolution 9
  time_zone VARCHAR,               -- IANA time zone
  country_iso3 VARCHAR,
  osm_way_ids BIGINT[], osm_offsets DOUBLE[],
  region VARCHAR,                  -- synthetic_west or synthetic_central
  tile_id VARCHAR,
  map_version VARCHAR
);

CREATE TABLE hourly_stats (        -- one row per segment, UTC date and UTC hour with at least one observation
  dseg_id BIGINT,
  observation_date DATE,           -- UTC date, September 1 to 21, 2025
  hour_utc INTEGER,                -- UTC hour, 0 to 23
  avg_speed_kph DOUBLE,            -- arithmetic mean
  harmonic_speed_kph DOUBLE,       -- harmonic mean, use it for travel time
  median_speed_kph DOUBLE,
  stddev_speed_kph DOUBLE,
  speed_percentiles_kph DOUBLE[],  -- 19 percentiles, p5 to p95 in steps of 5. Null when the hour rests on one observation
  tile_id VARCHAR,
  map_version VARCHAR
);

CREATE TABLE aadt_segments (       -- one row per directional segment, region and year. Segments without an estimate are absent
  region VARCHAR,
  vintage_year INTEGER,            -- 2024 or 2025
  segment_id BIGINT,               -- the same id as dseg_id in segments
  frc INTEGER, frc_delivered INTEGER,
  openlr VARCHAR, osm_id VARCHAR, gers_id VARCHAR,  -- location references, empty here
  aadt BIGINT,                     -- annual average daily traffic, vehicles per day in the direction of the segment
  aadt_by_day BIGINT[],            -- 7 values, Monday to Sunday
  aadt_by_day_hour BIGINT[],       -- 168 values in local time, Monday 00:00 to Sunday 23:00
  geometry_wkt VARCHAR,
  min_lon DOUBLE, min_lat DOUBLE, max_lon DOUBLE, max_lat DOUBLE,
  h3_r9 VARCHAR,
  length_m DOUBLE,
  source_file VARCHAR
);

CREATE TABLE coverage (            -- one row per region, year and road class
  region VARCHAR,
  vintage_year INTEGER,
  frc_key VARCHAR,
  frc INTEGER,
  frc_label VARCHAR,
  total_length_m DOUBLE,           -- length of the network in this road class
  covered_length_m DOUBLE,         -- length with a volume estimate
  coverage_pct DOUBLE,
  source_file VARCHAR
);
