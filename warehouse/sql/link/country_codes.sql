-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per three-letter country code a store reports
-- keys: alpha3
-- ISO 3166-1 country code table (P15.23): every officially assigned alpha-2 code with its alpha-3 code
-- (249 codes, as ISO 3166-1 lists them), plus Apple's App Store storefront code XKS for Kosovo, which ISO
-- does not assign, mapped to the user-assigned code XK that every other source uses for Kosovo. Static
-- reference data with no input: a store's alpha-3 territory is turned into alpha-2 by exact lookup of
-- alpha3 (V-07); a code missing here maps to nothing and is never guessed.
WITH codes (alpha2, alpha3, assignment) AS (
    VALUES
        ('AD', 'AND', 'official'), ('AE', 'ARE', 'official'), ('AF', 'AFG', 'official'), ('AG', 'ATG', 'official'),
        ('AI', 'AIA', 'official'), ('AL', 'ALB', 'official'), ('AM', 'ARM', 'official'), ('AO', 'AGO', 'official'),
        ('AQ', 'ATA', 'official'), ('AR', 'ARG', 'official'), ('AS', 'ASM', 'official'), ('AT', 'AUT', 'official'),
        ('AU', 'AUS', 'official'), ('AW', 'ABW', 'official'), ('AX', 'ALA', 'official'), ('AZ', 'AZE', 'official'),
        ('BA', 'BIH', 'official'), ('BB', 'BRB', 'official'), ('BD', 'BGD', 'official'), ('BE', 'BEL', 'official'),
        ('BF', 'BFA', 'official'), ('BG', 'BGR', 'official'), ('BH', 'BHR', 'official'), ('BI', 'BDI', 'official'),
        ('BJ', 'BEN', 'official'), ('BL', 'BLM', 'official'), ('BM', 'BMU', 'official'), ('BN', 'BRN', 'official'),
        ('BO', 'BOL', 'official'), ('BQ', 'BES', 'official'), ('BR', 'BRA', 'official'), ('BS', 'BHS', 'official'),
        ('BT', 'BTN', 'official'), ('BV', 'BVT', 'official'), ('BW', 'BWA', 'official'), ('BY', 'BLR', 'official'),
        ('BZ', 'BLZ', 'official'), ('CA', 'CAN', 'official'), ('CC', 'CCK', 'official'), ('CD', 'COD', 'official'),
        ('CF', 'CAF', 'official'), ('CG', 'COG', 'official'), ('CH', 'CHE', 'official'), ('CI', 'CIV', 'official'),
        ('CK', 'COK', 'official'), ('CL', 'CHL', 'official'), ('CM', 'CMR', 'official'), ('CN', 'CHN', 'official'),
        ('CO', 'COL', 'official'), ('CR', 'CRI', 'official'), ('CU', 'CUB', 'official'), ('CV', 'CPV', 'official'),
        ('CW', 'CUW', 'official'), ('CX', 'CXR', 'official'), ('CY', 'CYP', 'official'), ('CZ', 'CZE', 'official'),
        ('DE', 'DEU', 'official'), ('DJ', 'DJI', 'official'), ('DK', 'DNK', 'official'), ('DM', 'DMA', 'official'),
        ('DO', 'DOM', 'official'), ('DZ', 'DZA', 'official'), ('EC', 'ECU', 'official'), ('EE', 'EST', 'official'),
        ('EG', 'EGY', 'official'), ('EH', 'ESH', 'official'), ('ER', 'ERI', 'official'), ('ES', 'ESP', 'official'),
        ('ET', 'ETH', 'official'), ('FI', 'FIN', 'official'), ('FJ', 'FJI', 'official'), ('FK', 'FLK', 'official'),
        ('FM', 'FSM', 'official'), ('FO', 'FRO', 'official'), ('FR', 'FRA', 'official'), ('GA', 'GAB', 'official'),
        ('GB', 'GBR', 'official'), ('GD', 'GRD', 'official'), ('GE', 'GEO', 'official'), ('GF', 'GUF', 'official'),
        ('GG', 'GGY', 'official'), ('GH', 'GHA', 'official'), ('GI', 'GIB', 'official'), ('GL', 'GRL', 'official'),
        ('GM', 'GMB', 'official'), ('GN', 'GIN', 'official'), ('GP', 'GLP', 'official'), ('GQ', 'GNQ', 'official'),
        ('GR', 'GRC', 'official'), ('GS', 'SGS', 'official'), ('GT', 'GTM', 'official'), ('GU', 'GUM', 'official'),
        ('GW', 'GNB', 'official'), ('GY', 'GUY', 'official'), ('HK', 'HKG', 'official'), ('HM', 'HMD', 'official'),
        ('HN', 'HND', 'official'), ('HR', 'HRV', 'official'), ('HT', 'HTI', 'official'), ('HU', 'HUN', 'official'),
        ('ID', 'IDN', 'official'), ('IE', 'IRL', 'official'), ('IL', 'ISR', 'official'), ('IM', 'IMN', 'official'),
        ('IN', 'IND', 'official'), ('IO', 'IOT', 'official'), ('IQ', 'IRQ', 'official'), ('IR', 'IRN', 'official'),
        ('IS', 'ISL', 'official'), ('IT', 'ITA', 'official'), ('JE', 'JEY', 'official'), ('JM', 'JAM', 'official'),
        ('JO', 'JOR', 'official'), ('JP', 'JPN', 'official'), ('KE', 'KEN', 'official'), ('KG', 'KGZ', 'official'),
        ('KH', 'KHM', 'official'), ('KI', 'KIR', 'official'), ('KM', 'COM', 'official'), ('KN', 'KNA', 'official'),
        ('KP', 'PRK', 'official'), ('KR', 'KOR', 'official'), ('KW', 'KWT', 'official'), ('KY', 'CYM', 'official'),
        ('KZ', 'KAZ', 'official'), ('LA', 'LAO', 'official'), ('LB', 'LBN', 'official'), ('LC', 'LCA', 'official'),
        ('LI', 'LIE', 'official'), ('LK', 'LKA', 'official'), ('LR', 'LBR', 'official'), ('LS', 'LSO', 'official'),
        ('LT', 'LTU', 'official'), ('LU', 'LUX', 'official'), ('LV', 'LVA', 'official'), ('LY', 'LBY', 'official'),
        ('MA', 'MAR', 'official'), ('MC', 'MCO', 'official'), ('MD', 'MDA', 'official'), ('ME', 'MNE', 'official'),
        ('MF', 'MAF', 'official'), ('MG', 'MDG', 'official'), ('MH', 'MHL', 'official'), ('MK', 'MKD', 'official'),
        ('ML', 'MLI', 'official'), ('MM', 'MMR', 'official'), ('MN', 'MNG', 'official'), ('MO', 'MAC', 'official'),
        ('MP', 'MNP', 'official'), ('MQ', 'MTQ', 'official'), ('MR', 'MRT', 'official'), ('MS', 'MSR', 'official'),
        ('MT', 'MLT', 'official'), ('MU', 'MUS', 'official'), ('MV', 'MDV', 'official'), ('MW', 'MWI', 'official'),
        ('MX', 'MEX', 'official'), ('MY', 'MYS', 'official'), ('MZ', 'MOZ', 'official'), ('NA', 'NAM', 'official'),
        ('NC', 'NCL', 'official'), ('NE', 'NER', 'official'), ('NF', 'NFK', 'official'), ('NG', 'NGA', 'official'),
        ('NI', 'NIC', 'official'), ('NL', 'NLD', 'official'), ('NO', 'NOR', 'official'), ('NP', 'NPL', 'official'),
        ('NR', 'NRU', 'official'), ('NU', 'NIU', 'official'), ('NZ', 'NZL', 'official'), ('OM', 'OMN', 'official'),
        ('PA', 'PAN', 'official'), ('PE', 'PER', 'official'), ('PF', 'PYF', 'official'), ('PG', 'PNG', 'official'),
        ('PH', 'PHL', 'official'), ('PK', 'PAK', 'official'), ('PL', 'POL', 'official'), ('PM', 'SPM', 'official'),
        ('PN', 'PCN', 'official'), ('PR', 'PRI', 'official'), ('PS', 'PSE', 'official'), ('PT', 'PRT', 'official'),
        ('PW', 'PLW', 'official'), ('PY', 'PRY', 'official'), ('QA', 'QAT', 'official'), ('RE', 'REU', 'official'),
        ('RO', 'ROU', 'official'), ('RS', 'SRB', 'official'), ('RU', 'RUS', 'official'), ('RW', 'RWA', 'official'),
        ('SA', 'SAU', 'official'), ('SB', 'SLB', 'official'), ('SC', 'SYC', 'official'), ('SD', 'SDN', 'official'),
        ('SE', 'SWE', 'official'), ('SG', 'SGP', 'official'), ('SH', 'SHN', 'official'), ('SI', 'SVN', 'official'),
        ('SJ', 'SJM', 'official'), ('SK', 'SVK', 'official'), ('SL', 'SLE', 'official'), ('SM', 'SMR', 'official'),
        ('SN', 'SEN', 'official'), ('SO', 'SOM', 'official'), ('SR', 'SUR', 'official'), ('SS', 'SSD', 'official'),
        ('ST', 'STP', 'official'), ('SV', 'SLV', 'official'), ('SX', 'SXM', 'official'), ('SY', 'SYR', 'official'),
        ('SZ', 'SWZ', 'official'), ('TC', 'TCA', 'official'), ('TD', 'TCD', 'official'), ('TF', 'ATF', 'official'),
        ('TG', 'TGO', 'official'), ('TH', 'THA', 'official'), ('TJ', 'TJK', 'official'), ('TK', 'TKL', 'official'),
        ('TL', 'TLS', 'official'), ('TM', 'TKM', 'official'), ('TN', 'TUN', 'official'), ('TO', 'TON', 'official'),
        ('TR', 'TUR', 'official'), ('TT', 'TTO', 'official'), ('TV', 'TUV', 'official'), ('TW', 'TWN', 'official'),
        ('TZ', 'TZA', 'official'), ('UA', 'UKR', 'official'), ('UG', 'UGA', 'official'), ('UM', 'UMI', 'official'),
        ('US', 'USA', 'official'), ('UY', 'URY', 'official'), ('UZ', 'UZB', 'official'), ('VA', 'VAT', 'official'),
        ('VC', 'VCT', 'official'), ('VE', 'VEN', 'official'), ('VG', 'VGB', 'official'), ('VI', 'VIR', 'official'),
        ('VN', 'VNM', 'official'), ('VU', 'VUT', 'official'), ('WF', 'WLF', 'official'), ('WS', 'WSM', 'official'),
        ('XK', 'XKS', 'user_assigned'), ('YE', 'YEM', 'official'), ('YT', 'MYT', 'official'), ('ZA', 'ZAF', 'official'),
        ('ZM', 'ZMB', 'official'), ('ZW', 'ZWE', 'official')
)
SELECT
    CAST(alpha2 AS VARCHAR) AS alpha2,
    CAST(alpha3 AS VARCHAR) AS alpha3,
    CAST(assignment AS VARCHAR) AS assignment
FROM codes
