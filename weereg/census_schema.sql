CREATE TABLE IF NOT EXISTS weereg.census (
  `station_uuid` char(36) NOT NULL,
  `weewx_info` varchar(64) NOT NULL,
  `python_info` varchar(64) DEFAULT NULL,
  `platform_info` varchar(128) DEFAULT NULL,
  `config_path` varchar(255) DEFAULT NULL,
  `entry_path` varchar(255) DEFAULT NULL,
  `last_seen` int NOT NULL,
  KEY `index_station_uuid` (`station_uuid`),
  KEY `index_last_seen` (`last_seen`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8mb4;
