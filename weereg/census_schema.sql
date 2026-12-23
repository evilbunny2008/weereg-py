CREATE TABLE IF NOT EXISTS weereg.census (
  `station_uuid` char(36) NOT NULL,
  `weewx_info` varchar(64) NOT NULL,
  `python_info` varchar(64) DEFAULT NULL,
  `platform_info` varchar(128) DEFAULT NULL,
  `config_path` varchar(255) DEFAULT NULL,
  `entry_path` varchar(255) DEFAULT NULL,
  `last_seen` int NOT NULL,
  -- Where the record came from:
  --   'census'   posted by WeeWX 5.7 or later. station_uuid is random.
  --   'registry' details posted to the registry by an older WeeWX, redirected here.
  --   'history'  copied from the stations table by 'flask migrate-census'.
  -- For 'registry' and 'history', station_uuid is derived from station_url.
  `source` varchar(16) NOT NULL DEFAULT 'census',
  KEY `index_station_uuid` (`station_uuid`),
  KEY `index_last_seen` (`last_seen`),
  KEY `index_source` (`source`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8mb4;
