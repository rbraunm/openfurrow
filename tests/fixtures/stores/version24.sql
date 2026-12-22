BEGIN TRANSACTION;
CREATE TABLE account (
	"accountID" INTEGER NOT NULL, 
	"userName" VARCHAR NOT NULL, 
	"displayName" VARCHAR NOT NULL, 
	email VARCHAR, 
	locale VARCHAR, 
	active BOOLEAN NOT NULL, 
	"passwordHash" VARCHAR, 
	"createdAt" DATETIME NOT NULL, 
	PRIMARY KEY ("accountID"), 
	UNIQUE ("userName")
);
INSERT INTO "account" VALUES(1,'ana','Ana Ruiz','ana@example.org',NULL,1,'scrypt$32768$8$1$XCXqavpxQLI5XFFxlh0z1Q==$fC37BJgbwlv5Oa8q6UNioWMU4NyVT5Guvxg80qErSME=','2026-12-22 07:20:11.076087');
CREATE TABLE "accountGroup" (
	"groupID" INTEGER NOT NULL, 
	name VARCHAR NOT NULL, 
	"providerName" VARCHAR, 
	PRIMARY KEY ("groupID"), 
	UNIQUE (name), 
	FOREIGN KEY("providerName") REFERENCES "identityProvider" ("providerName") ON DELETE CASCADE
);
CREATE TABLE application (
	"trialCode" VARCHAR NOT NULL, 
	"applicationCode" VARCHAR NOT NULL, 
	ordinal INTEGER NOT NULL, 
	timing VARCHAR, 
	date DATE, 
	time TIME, 
	method VARCHAR, 
	placement VARCHAR, 
	equipment VARCHAR, 
	nozzle VARCHAR, 
	"pressureValue" DOUBLE, 
	"pressureUnit" VARCHAR, 
	"sprayQuality" VARCHAR, 
	"travelSpeedValue" DOUBLE, 
	"travelSpeedUnit" VARCHAR, 
	"sprayVolumeValue" DOUBLE, 
	"sprayVolumeUnit" VARCHAR, 
	"cropStage" VARCHAR, 
	"targetStage" VARCHAR, 
	"airTemperatureValue" DOUBLE, 
	"airTemperatureUnit" VARCHAR, 
	"relativeHumidity" DOUBLE, 
	"windSpeedValue" DOUBLE, 
	"windSpeedUnit" VARCHAR, 
	"cloudCover" DOUBLE, 
	"soilMoisture" VARCHAR, 
	notes VARCHAR, 
	PRIMARY KEY ("trialCode", "applicationCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "application" VALUES('PAGES-1','A',0,'BBCH 31','2025-04-28','09:30:00.000000','Broadcast spray','Foliar','Plot sprayer','XR 11002',250.0,'kPa','medium',6.0,'km/h',200.0,'L/ha','BBCH 31','First lesions',14.5,'C',64.5,2.1,'m/s',30.0,'moist','Dew on the crop');
INSERT INTO "application" VALUES('PAGES-1','B',1,'BBCH 39',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
CREATE TABLE assessment (
	"trialCode" VARCHAR NOT NULL, 
	"assessmentCode" VARCHAR NOT NULL, 
	ordinal INTEGER NOT NULL, 
	"ratingCode" VARCHAR NOT NULL, 
	timing VARCHAR, 
	date DATE, 
	"cropStage" VARCHAR, 
	"targetStage" VARCHAR, 
	"timedFromApplicationCode" VARCHAR, 
	"assessedBy" VARCHAR, 
	"sampleSizeValue" DOUBLE, 
	"sampleSizeUnit" VARCHAR, 
	notes VARCHAR, 
	"efficacyMethod" VARCHAR, 
	"efficacyBaselineAssessmentCode" VARCHAR, 
	"untreatedCheck" VARCHAR NOT NULL, 
	"subsampleCount" INTEGER, 
	"subsampleRule" VARCHAR, 
	PRIMARY KEY ("trialCode", "assessmentCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "assessment" VALUES('PAGES-1','SEV0',0,'SEV','Before A','2025-04-27',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'included',3,'mean');
INSERT INTO "assessment" VALUES('PAGES-1','YIELD',1,'YIELD','Harvest',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'included',NULL,NULL);
INSERT INTO "assessment" VALUES('PAGES-1','LODGE',2,'LODGE',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'included',NULL,NULL);
INSERT INTO "assessment" VALUES('PAGES-1','SEV14',3,'SEV','14 DA-A','2025-05-12','BBCH 37','Pycnidia','A','Field team',10.0,'leaves','Windy','hendersonTilton','SEV0','included',NULL,NULL);
INSERT INTO "assessment" VALUES('yatesOats1935','yield',0,'yield',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'included',NULL,NULL);
CREATE TABLE "auditEvent" (
	"eventID" INTEGER NOT NULL, 
	at DATETIME NOT NULL, 
	"actorKind" VARCHAR NOT NULL, 
	"actorName" VARCHAR, 
	surface VARCHAR NOT NULL, 
	action VARCHAR NOT NULL, 
	scope VARCHAR NOT NULL, 
	"detailJSON" VARCHAR NOT NULL, 
	PRIMARY KEY ("eventID")
);
INSERT INTO "auditEvent" VALUES(1,'2026-12-01 09:00:00.000000','operator',NULL,'library','place.add','place:station','{"name": "Research station"}');
INSERT INTO "auditEvent" VALUES(2,'2026-12-01 09:00:00.000000','operator',NULL,'library','place.add','place:station/trials','{"name": "Trials"}');
INSERT INTO "auditEvent" VALUES(3,'2026-12-01 09:00:00.000000','operator',NULL,'library','place.add','place:station/trials/study','{"name": "Study"}');
INSERT INTO "auditEvent" VALUES(4,'2026-12-01 09:00:00.000000','operator',NULL,'library','trial.add','trial:PAGES-1','{"place": "station/trials/study"}');
INSERT INTO "auditEvent" VALUES(5,'2026-12-01 09:00:00.000000','operator',NULL,'library','trial.add','trial:yatesOats1935','{"place": "station/trials/study"}');
INSERT INTO "auditEvent" VALUES(6,'2026-12-01 09:00:00.000000','operator',NULL,'library','values.import','trial:yatesOats1935','{"assessments": ["yield"], "file": "observations.csv", "receivedFile": 1, "sha256": "5babceb3d6f921e5c1f64ab0bdb9ef39f1b2c921b08e948ad6618d25d48f3d09", "sheet": null, "values": 18}');
INSERT INTO "auditEvent" VALUES(7,'2026-12-01 09:00:00.000000','operator',NULL,'library','values.record','trial:yatesOats1935','{"assessment": "yield", "changes": [{"after": 100.5, "before": 143.0, "plot": 101, "subsample": null}], "reason": "scale read again"}');
INSERT INTO "auditEvent" VALUES(8,'2026-12-01 09:00:00.000000','operator',NULL,'library','deviation.record','trial:yatesOats1935','{"deviation": {"applicationCode": null, "appliedTreatmentCode": null, "assessmentCode": null, "blocks": [], "consequence": "none", "description": "Hail", "excludedAssessmentCodes": [], "excludedFrom": null, "extent": "plots", "kind": "plotLostOrDamaged", "noticedBy": "Field lead", "noticedOn": "2026-06-09", "number": 1, "plotNumbers": [101], "withdrawal": null}}');
INSERT INTO "auditEvent" VALUES(9,'2026-12-01 09:00:00.000000','operator',NULL,'library','trial.close','trial:yatesOats1935','{"after": "2026-11-30", "before": null}');
INSERT INTO "auditEvent" VALUES(10,'2026-12-01 09:00:00.000000','operator',NULL,'library','retention.hold','trial:yatesOats1935','{"reason": "Grant audit"}');
INSERT INTO "auditEvent" VALUES(11,'2026-12-01 09:00:00.000000','operator',NULL,'library','setting.set','server','{"after": {"source": "server", "value": 0.1}, "before": {"source": "default", "value": 0.05}, "key": "analysis.significanceLevel"}');
INSERT INTO "auditEvent" VALUES(12,'2026-12-01 09:00:00.000000','operator',NULL,'library','account.create','server','{"userName": "ana"}');
INSERT INTO "auditEvent" VALUES(13,'2026-12-01 09:00:00.000000','operator',NULL,'library','role.assign','server','{"roleCode": "administrator", "scope": "server", "userName": "ana"}');
CREATE TABLE "authToken" (
	"tokenHash" VARCHAR NOT NULL, 
	"accountID" INTEGER NOT NULL, 
	kind VARCHAR NOT NULL, 
	name VARCHAR, 
	"createdAt" DATETIME NOT NULL, 
	"expiresAt" DATETIME, 
	PRIMARY KEY ("tokenHash"), 
	FOREIGN KEY("accountID") REFERENCES account ("accountID") ON DELETE CASCADE
);
CREATE TABLE "checkPlot" (
	"trialCode" VARCHAR NOT NULL, 
	"plotNumber" INTEGER NOT NULL, 
	block INTEGER NOT NULL, 
	"pairedPlots" TEXT NOT NULL, 
	PRIMARY KEY ("trialCode", "plotNumber"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "checkPlot" VALUES('PAGES-1',10101,1,'[101]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10102,1,'[102]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10103,1,'[103]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10104,1,'[104]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10201,2,'[201]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10202,2,'[202]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10203,2,'[203]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10204,2,'[204]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10301,3,'[301]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10302,3,'[302]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10303,3,'[303]');
INSERT INTO "checkPlot" VALUES('PAGES-1',10304,3,'[304]');
CREATE TABLE "customRole" (
	"roleCode" VARCHAR NOT NULL, 
	name VARCHAR NOT NULL, 
	"permissionsJSON" VARCHAR NOT NULL, 
	PRIMARY KEY ("roleCode")
);
CREATE TABLE deviation (
	"trialCode" VARCHAR NOT NULL, 
	number INTEGER NOT NULL, 
	kind VARCHAR NOT NULL, 
	"noticedOn" DATE NOT NULL, 
	"noticedBy" VARCHAR NOT NULL, 
	description TEXT NOT NULL, 
	extent VARCHAR NOT NULL, 
	blocks TEXT NOT NULL, 
	"plotNumbers" TEXT NOT NULL, 
	"applicationCode" VARCHAR, 
	"assessmentCode" VARCHAR, 
	"appliedTreatmentCode" VARCHAR, 
	consequence VARCHAR NOT NULL, 
	"excludedFrom" DATE, 
	"excludedAssessmentCodes" TEXT NOT NULL, 
	"withdrawnOn" DATE, 
	"withdrawnBy" VARCHAR, 
	"withdrawalReason" TEXT, 
	PRIMARY KEY ("trialCode", number), 
	CONSTRAINT "deviationWithdrawalWhole" CHECK (CASE WHEN ("withdrawnOn" IS NULL) THEN 0 ELSE 1 END + CASE WHEN ("withdrawnBy" IS NULL) THEN 0 ELSE 1 END + CASE WHEN ("withdrawalReason" IS NULL) THEN 0 ELSE 1 END IN (0, 3)), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "deviation" VALUES('yatesOats1935',1,'plotLostOrDamaged','2026-06-09','Field lead','Hail','plots','[]','[101]',NULL,NULL,NULL,'none',NULL,'[]',NULL,NULL,NULL);
CREATE TABLE "discoveredInstitution" (
	"providerName" VARCHAR NOT NULL, 
	"entityID" VARCHAR NOT NULL, 
	"displayNamesJSON" TEXT NOT NULL, 
	"scopesJSON" TEXT NOT NULL, 
	"registrationAuthority" VARCHAR, 
	"searchText" TEXT NOT NULL, 
	PRIMARY KEY ("providerName", "entityID"), 
	FOREIGN KEY("providerName") REFERENCES "discoveryList" ("providerName") ON DELETE CASCADE
);
CREATE TABLE "discoveryList" (
	"providerName" VARCHAR NOT NULL, 
	"fetchedAt" DATETIME NOT NULL, 
	"validUntil" DATETIME NOT NULL, 
	PRIMARY KEY ("providerName"), 
	FOREIGN KEY("providerName") REFERENCES "identityProvider" ("providerName") ON DELETE CASCADE
);
CREATE TABLE "externalIdentity" (
	"providerName" VARCHAR NOT NULL, 
	subject VARCHAR NOT NULL, 
	"accountID" INTEGER NOT NULL, 
	PRIMARY KEY ("providerName", subject), 
	FOREIGN KEY("providerName") REFERENCES "identityProvider" ("providerName") ON DELETE CASCADE, 
	FOREIGN KEY("accountID") REFERENCES account ("accountID") ON DELETE CASCADE
);
CREATE TABLE factor (
	"trialCode" VARCHAR NOT NULL, 
	"factorCode" VARCHAR NOT NULL, 
	ordinal INTEGER NOT NULL, 
	name VARCHAR NOT NULL, 
	PRIMARY KEY ("trialCode", "factorCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "factor" VALUES('PAGES-1','F',0,'Fungicide');
INSERT INTO "factor" VALUES('PAGES-1','N',1,'Nitrogen');
CREATE TABLE "factorLevel" (
	"trialCode" VARCHAR NOT NULL, 
	"factorCode" VARCHAR NOT NULL, 
	"levelCode" VARCHAR NOT NULL, 
	ordinal INTEGER NOT NULL, 
	name VARCHAR NOT NULL, 
	PRIMARY KEY ("trialCode", "factorCode", "levelCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "factorLevel" VALUES('PAGES-1','F','F0',0,'None');
INSERT INTO "factorLevel" VALUES('PAGES-1','F','F1',1,'Program');
INSERT INTO "factorLevel" VALUES('PAGES-1','N','N1',0,'120 kg N/ha');
INSERT INTO "factorLevel" VALUES('PAGES-1','N','N2',1,'180 kg N/ha');
CREATE TABLE "groupMember" (
	"groupID" INTEGER NOT NULL, 
	"accountID" INTEGER NOT NULL, 
	PRIMARY KEY ("groupID", "accountID"), 
	FOREIGN KEY("groupID") REFERENCES "accountGroup" ("groupID") ON DELETE CASCADE, 
	FOREIGN KEY("accountID") REFERENCES account ("accountID") ON DELETE CASCADE
);
CREATE TABLE "hierarchyLevel" (
	"levelCode" VARCHAR NOT NULL, 
	ordinal INTEGER NOT NULL, 
	name VARCHAR, 
	PRIMARY KEY ("levelCode"), 
	UNIQUE (ordinal)
);
INSERT INTO "hierarchyLevel" VALUES('organization',0,NULL);
INSERT INTO "hierarchyLevel" VALUES('project',1,NULL);
INSERT INTO "hierarchyLevel" VALUES('study',2,NULL);
CREATE TABLE "identityProvider" (
	"providerName" VARCHAR NOT NULL, 
	kind VARCHAR NOT NULL, 
	"settingsJSON" TEXT NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	"tokenHash" VARCHAR, 
	PRIMARY KEY ("providerName")
);
CREATE TABLE observation (
	"trialCode" VARCHAR NOT NULL, 
	"plotNumber" INTEGER NOT NULL, 
	"assessmentCode" VARCHAR NOT NULL, 
	subsample INTEGER NOT NULL, 
	"numericValue" DOUBLE, 
	"textValue" VARCHAR, 
	"outOfRangeConfirmed" BOOLEAN NOT NULL, 
	PRIMARY KEY ("trialCode", "plotNumber", "assessmentCode", subsample), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "observation" VALUES('yatesOats1935',102,'yield',0,129.75,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',103,'yield',0,133.25,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',201,'yield',0,121.25,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',202,'yield',0,87.25,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',203,'yield',0,113.25,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',301,'yield',0,86.75,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',302,'yield',0,82.5,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',303,'yield',0,118.5,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',401,'yield',0,95.0,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',402,'yield',0,91.5,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',403,'yield',0,108.0,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',501,'yield',0,92.0,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',502,'yield',0,95.5,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',503,'yield',0,85.25,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',601,'yield',0,89.5,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',602,'yield',0,109.0,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',603,'yield',0,90.25,NULL,0);
INSERT INTO "observation" VALUES('yatesOats1935',101,'yield',0,100.5,NULL,0);
CREATE TABLE "observationRevision" (
	"trialCode" VARCHAR NOT NULL, 
	"plotNumber" INTEGER NOT NULL, 
	"assessmentCode" VARCHAR NOT NULL, 
	subsample INTEGER NOT NULL, 
	revision INTEGER NOT NULL, 
	"numericValue" DOUBLE, 
	"textValue" VARCHAR, 
	removed BOOLEAN NOT NULL, 
	"outOfRangeConfirmed" BOOLEAN NOT NULL, 
	"recordedAt" DATETIME NOT NULL, 
	"actorKind" VARCHAR NOT NULL, 
	"actorName" VARCHAR, 
	surface VARCHAR NOT NULL, 
	source VARCHAR NOT NULL, 
	reason VARCHAR, 
	"observedAt" VARCHAR, 
	"observedBy" VARCHAR, 
	"observedWhere" VARCHAR, 
	PRIMARY KEY ("trialCode", "plotNumber", "assessmentCode", subsample, revision), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "observationRevision" VALUES('yatesOats1935',101,'yield',0,1,143.0,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',102,'yield',0,1,129.75,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',103,'yield',0,1,133.25,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',201,'yield',0,1,121.25,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',202,'yield',0,1,87.25,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',203,'yield',0,1,113.25,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',301,'yield',0,1,86.75,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',302,'yield',0,1,82.5,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',303,'yield',0,1,118.5,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',401,'yield',0,1,95.0,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',402,'yield',0,1,91.5,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',403,'yield',0,1,108.0,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',501,'yield',0,1,92.0,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',502,'yield',0,1,95.5,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',503,'yield',0,1,85.25,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',601,'yield',0,1,89.5,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',602,'yield',0,1,109.0,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',603,'yield',0,1,90.25,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','imported',NULL,NULL,NULL,NULL);
INSERT INTO "observationRevision" VALUES('yatesOats1935',101,'yield',0,2,100.5,NULL,0,0,'2026-12-01 09:00:00.000000','operator',NULL,'library','entered','scale read again',NULL,NULL,NULL);
CREATE TABLE "pendingSignIn" (
	"keyHash" VARCHAR NOT NULL, 
	"providerName" VARCHAR NOT NULL, 
	"stateJSON" TEXT NOT NULL, 
	"expiresAt" DATETIME NOT NULL, 
	PRIMARY KEY ("keyHash"), 
	FOREIGN KEY("providerName") REFERENCES "identityProvider" ("providerName") ON DELETE CASCADE
);
CREATE TABLE place (
	"placeID" INTEGER NOT NULL, 
	"levelCode" VARCHAR NOT NULL, 
	"parentID" INTEGER, 
	code VARCHAR NOT NULL, 
	name VARCHAR NOT NULL, 
	PRIMARY KEY ("placeID"), 
	FOREIGN KEY("levelCode") REFERENCES "hierarchyLevel" ("levelCode"), 
	FOREIGN KEY("parentID") REFERENCES place ("placeID")
);
INSERT INTO "place" VALUES(1,'organization',NULL,'station','Research station');
INSERT INTO "place" VALUES(2,'project',1,'trials','Trials');
INSERT INTO "place" VALUES(3,'study',2,'study','Study');
CREATE TABLE planting (
	"trialCode" VARCHAR NOT NULL, 
	cultivar VARCHAR, 
	"cropEPPOCode" VARCHAR, 
	"sowingDate" DATE, 
	"seedingRateValue" DOUBLE, 
	"seedingRateUnit" VARCHAR, 
	"plantDensityValue" DOUBLE, 
	"plantDensityUnit" VARCHAR, 
	"rowSpacingValue" DOUBLE, 
	"rowSpacingUnit" VARCHAR, 
	"inRowSpacingValue" DOUBLE, 
	"inRowSpacingUnit" VARCHAR, 
	"sowingDepthValue" DOUBLE, 
	"sowingDepthUnit" VARCHAR, 
	"emergenceDate" DATE, 
	"precedingCrop" VARCHAR, 
	tillage VARCHAR, 
	"trainingSystem" VARCHAR, 
	rootstock VARCHAR, 
	"plantedYear" INTEGER, 
	notes VARCHAR, 
	PRIMARY KEY ("trialCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "planting" VALUES('PAGES-1','Skyfall','TRZAW','2024-10-02',350.0,'seeds/m2',NULL,NULL,12.5,'cm',NULL,NULL,NULL,NULL,'2024-10-14','Oilseed rape','Plough',NULL,NULL,NULL,NULL);
CREATE TABLE plot (
	"trialCode" VARCHAR NOT NULL, 
	"plotNumber" INTEGER NOT NULL, 
	block INTEGER NOT NULL, 
	"positionInBlock" INTEGER NOT NULL, 
	"mainPlot" INTEGER, 
	"treatmentCode" VARCHAR NOT NULL, 
	PRIMARY KEY ("trialCode", "plotNumber"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "plot" VALUES('PAGES-1',101,1,1,NULL,'F0N1');
INSERT INTO "plot" VALUES('PAGES-1',102,1,2,NULL,'F0N2');
INSERT INTO "plot" VALUES('PAGES-1',103,1,3,NULL,'F1N1');
INSERT INTO "plot" VALUES('PAGES-1',104,1,4,NULL,'F1N2');
INSERT INTO "plot" VALUES('PAGES-1',201,2,1,NULL,'F1N2');
INSERT INTO "plot" VALUES('PAGES-1',202,2,2,NULL,'F1N1');
INSERT INTO "plot" VALUES('PAGES-1',203,2,3,NULL,'F0N1');
INSERT INTO "plot" VALUES('PAGES-1',204,2,4,NULL,'F0N2');
INSERT INTO "plot" VALUES('PAGES-1',301,3,1,NULL,'F0N2');
INSERT INTO "plot" VALUES('PAGES-1',302,3,2,NULL,'F1N2');
INSERT INTO "plot" VALUES('PAGES-1',303,3,3,NULL,'F1N1');
INSERT INTO "plot" VALUES('PAGES-1',304,3,4,NULL,'F0N1');
INSERT INTO "plot" VALUES('yatesOats1935',101,1,1,NULL,'victory');
INSERT INTO "plot" VALUES('yatesOats1935',102,1,2,NULL,'marvellous');
INSERT INTO "plot" VALUES('yatesOats1935',103,1,3,NULL,'goldenRain');
INSERT INTO "plot" VALUES('yatesOats1935',201,2,1,NULL,'marvellous');
INSERT INTO "plot" VALUES('yatesOats1935',202,2,2,NULL,'victory');
INSERT INTO "plot" VALUES('yatesOats1935',203,2,3,NULL,'goldenRain');
INSERT INTO "plot" VALUES('yatesOats1935',301,3,1,NULL,'goldenRain');
INSERT INTO "plot" VALUES('yatesOats1935',302,3,2,NULL,'victory');
INSERT INTO "plot" VALUES('yatesOats1935',303,3,3,NULL,'marvellous');
INSERT INTO "plot" VALUES('yatesOats1935',401,4,1,NULL,'marvellous');
INSERT INTO "plot" VALUES('yatesOats1935',402,4,2,NULL,'victory');
INSERT INTO "plot" VALUES('yatesOats1935',403,4,3,NULL,'goldenRain');
INSERT INTO "plot" VALUES('yatesOats1935',501,5,1,NULL,'victory');
INSERT INTO "plot" VALUES('yatesOats1935',502,5,2,NULL,'goldenRain');
INSERT INTO "plot" VALUES('yatesOats1935',503,5,3,NULL,'marvellous');
INSERT INTO "plot" VALUES('yatesOats1935',601,6,1,NULL,'victory');
INSERT INTO "plot" VALUES('yatesOats1935',602,6,2,NULL,'marvellous');
INSERT INTO "plot" VALUES('yatesOats1935',603,6,3,NULL,'goldenRain');
CREATE TABLE "plotDimensions" (
	"trialCode" VARCHAR NOT NULL, 
	"grossLengthValue" DOUBLE, 
	"grossLengthUnit" VARCHAR, 
	"grossWidthValue" DOUBLE, 
	"grossWidthUnit" VARCHAR, 
	"netLengthValue" DOUBLE, 
	"netLengthUnit" VARCHAR, 
	"netWidthValue" DOUBLE, 
	"netWidthUnit" VARCHAR, 
	"alleyWidthValue" DOUBLE, 
	"alleyWidthUnit" VARCHAR, 
	notes VARCHAR, 
	PRIMARY KEY ("trialCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "plotDimensions" VALUES('PAGES-1',10.0,'m',2.0,'m',8.0,'m',1.5,'m',0.5,'m',NULL);
CREATE TABLE "providerSession" (
	"tokenHash" VARCHAR NOT NULL, 
	"providerName" VARCHAR NOT NULL, 
	subject VARCHAR NOT NULL, 
	"sessionID" VARCHAR, 
	"detailJSON" TEXT NOT NULL, 
	PRIMARY KEY ("tokenHash"), 
	FOREIGN KEY("tokenHash") REFERENCES "authToken" ("tokenHash") ON DELETE CASCADE, 
	FOREIGN KEY("providerName") REFERENCES "identityProvider" ("providerName") ON DELETE CASCADE
);
CREATE TABLE "provisionedResource" (
	"providerName" VARCHAR NOT NULL, 
	"resourceType" VARCHAR NOT NULL, 
	"resourceID" VARCHAR NOT NULL, 
	"accountID" INTEGER, 
	"groupID" INTEGER, 
	"documentJSON" TEXT NOT NULL, 
	PRIMARY KEY ("providerName", "resourceType", "resourceID"), 
	FOREIGN KEY("providerName") REFERENCES "identityProvider" ("providerName") ON DELETE CASCADE, 
	FOREIGN KEY("accountID") REFERENCES account ("accountID") ON DELETE CASCADE, 
	FOREIGN KEY("groupID") REFERENCES "accountGroup" ("groupID") ON DELETE CASCADE
);
CREATE TABLE rating (
	"trialCode" VARCHAR NOT NULL, 
	"ratingCode" VARCHAR NOT NULL, 
	ordinal INTEGER NOT NULL, 
	name VARCHAR NOT NULL, 
	"ratingType" VARCHAR, 
	"partRated" VARCHAR, 
	method VARCHAR, 
	"targetCode" VARCHAR, 
	"dataType" VARCHAR NOT NULL, 
	unit VARCHAR, 
	"minValue" DOUBLE, 
	"maxValue" DOUBLE, 
	"allowedValues" TEXT, 
	"measurementKind" VARCHAR NOT NULL, 
	transform VARCHAR NOT NULL, 
	"transformOffset" DOUBLE NOT NULL, 
	PRIMARY KEY ("trialCode", "ratingCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "rating" VALUES('PAGES-1','SEV',0,'Septoria severity','disease severity','flag leaf','Visual estimate','SEPT','numeric','%',0.0,100.0,NULL,'proportion','sqrt',0.5);
INSERT INTO "rating" VALUES('PAGES-1','YIELD',1,'Grain yield',NULL,NULL,NULL,NULL,'numeric','kg/ha',0.0,NULL,NULL,'unspecified','none',0.0);
INSERT INTO "rating" VALUES('PAGES-1','LODGE',2,'Lodging',NULL,NULL,NULL,NULL,'ordinal',NULL,NULL,NULL,'["none", "slight", "severe"]','unspecified','none',0.0);
INSERT INTO "rating" VALUES('yatesOats1935','yield',0,'Grain yield',NULL,NULL,NULL,NULL,'numeric','qtr-lb/plot',0.0,NULL,NULL,'unspecified','none',0.0);
CREATE TABLE "receivedFile" (
	"fileID" INTEGER NOT NULL, 
	"trialCode" VARCHAR NOT NULL, 
	kind VARCHAR NOT NULL, 
	"fileName" VARCHAR, 
	"sheetName" VARCHAR, 
	sha256 VARCHAR NOT NULL, 
	"sizeBytes" BIGINT NOT NULL, 
	content BLOB NOT NULL, 
	"mappingJSON" TEXT NOT NULL, 
	"producedJSON" TEXT NOT NULL, 
	"importedByKind" VARCHAR NOT NULL, 
	"importedByName" VARCHAR, 
	"importedAt" DATETIME NOT NULL, 
	PRIMARY KEY ("fileID"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "receivedFile" VALUES(1,'yatesOats1935','observations','observations.csv',NULL,'5babceb3d6f921e5c1f64ab0bdb9ef39f1b2c921b08e948ad6618d25d48f3d09',308,X'706C6F744E756D6265722C6173736573736D656E74436F64652C76616C75650A3130312C7969656C642C3134330A3130322C7969656C642C3132392E37350A3130332C7969656C642C3133332E32350A3230312C7969656C642C3132312E32350A3230322C7969656C642C38372E32350A3230332C7969656C642C3131332E32350A3330312C7969656C642C38362E37350A3330322C7969656C642C38322E350A3330332C7969656C642C3131382E350A3430312C7969656C642C39350A3430322C7969656C642C39312E350A3430332C7969656C642C3130380A3530312C7969656C642C39320A3530322C7969656C642C39352E350A3530332C7969656C642C38352E32350A3630312C7969656C642C38392E350A3630322C7969656C642C3130390A3630332C7969656C642C39302E32350A','{"assessmentCode": "assessmentCode", "assessmentColumns": [], "decimalSeparator": ".", "format": "long", "naTokens": ["", "NA", "na", "N/A"], "observedAt": null, "observedBy": null, "observedWhere": null, "plotNumber": "plotNumber", "subsample": null, "unreadColumns": [], "value": "value"}','{"assessments": {"yield": {"missing": 0, "plotsWithout": 0, "values": 18}}, "missing": 0, "values": 18}','operator',NULL,'2026-12-01 09:00:00.000000');
CREATE TABLE "replayClaim" (
	scope VARCHAR NOT NULL, 
	identifier VARCHAR NOT NULL, 
	"expiresAt" DATETIME NOT NULL, 
	PRIMARY KEY (scope, identifier)
);
CREATE TABLE "retentionHold" (
	"trialCode" VARCHAR NOT NULL, 
	reason TEXT NOT NULL, 
	"heldByKind" VARCHAR NOT NULL, 
	"heldByName" VARCHAR, 
	"heldAt" DATETIME NOT NULL, 
	PRIMARY KEY ("trialCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode")
);
INSERT INTO "retentionHold" VALUES('yatesOats1935','Grant audit','operator',NULL,'2026-12-01 09:00:00.000000');
CREATE TABLE "roleAssignment" (
	"assignmentID" INTEGER NOT NULL, 
	"roleCode" VARCHAR NOT NULL, 
	scope VARCHAR NOT NULL, 
	"accountID" INTEGER, 
	"groupID" INTEGER, 
	"ruleName" VARCHAR, 
	PRIMARY KEY ("assignmentID"), 
	CONSTRAINT "roleAssignmentHasOneHolder" CHECK (CASE WHEN ("accountID" IS NULL) THEN 0 ELSE 1 END + CASE WHEN ("groupID" IS NULL) THEN 0 ELSE 1 END + CASE WHEN ("ruleName" IS NULL) THEN 0 ELSE 1 END = 1), 
	FOREIGN KEY("accountID") REFERENCES account ("accountID") ON DELETE CASCADE, 
	FOREIGN KEY("groupID") REFERENCES "accountGroup" ("groupID") ON DELETE CASCADE, 
	FOREIGN KEY("ruleName") REFERENCES "workloadRule" ("ruleName") ON DELETE CASCADE
);
INSERT INTO "roleAssignment" VALUES(1,'administrator','server',1,NULL,NULL);
CREATE TABLE "scheduledTask" (
	name VARCHAR NOT NULL, 
	kind VARCHAR NOT NULL, 
	"parametersJSON" TEXT NOT NULL, 
	schedule VARCHAR NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	"timeLimitSeconds" INTEGER NOT NULL, 
	"nextRunAt" DATETIME, 
	"createdAt" DATETIME NOT NULL, 
	"ownerProvider" VARCHAR, 
	"ownerFeature" VARCHAR, 
	PRIMARY KEY (name), 
	CONSTRAINT "scheduledTaskHasOneOwner" CHECK (CASE WHEN ("ownerProvider" IS NULL) THEN 0 ELSE 1 END + CASE WHEN ("ownerFeature" IS NULL) THEN 0 ELSE 1 END <= 1), 
	FOREIGN KEY("ownerProvider") REFERENCES "identityProvider" ("providerName")
);
INSERT INTO "scheduledTask" VALUES('retentionPrune','retentionPrune','{}','15 3 * * *',1,1800,'2026-12-23 03:15:00.000000','2026-12-22 07:20:09.703459',NULL,'retention');
CREATE TABLE scheduler (
	host VARCHAR NOT NULL, 
	"processID" INTEGER NOT NULL, 
	"lastSeenAt" DATETIME NOT NULL, 
	"lastSucceededAt" DATETIME, 
	"lastFailedAt" DATETIME, 
	"lastFailure" TEXT, 
	PRIMARY KEY (host, "processID")
);
CREATE TABLE "settingValue" (
	scope VARCHAR NOT NULL, 
	"key" VARCHAR NOT NULL, 
	"valueJSON" VARCHAR NOT NULL, 
	PRIMARY KEY (scope, "key")
);
INSERT INTO "settingValue" VALUES('server','analysis.significanceLevel','0.1');
CREATE TABLE site (
	"trialCode" VARCHAR NOT NULL, 
	address VARCHAR, 
	latitude DOUBLE, 
	longitude DOUBLE, 
	"elevationValue" DOUBLE, 
	"elevationUnit" VARCHAR, 
	setting VARCHAR, 
	exposure VARCHAR, 
	slope VARCHAR, 
	PRIMARY KEY ("trialCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "site" VALUES('PAGES-1','Station Road',52.1234,-0.5678,85.0,'m','field','Open','2 %');
CREATE TABLE soil (
	"trialCode" VARCHAR NOT NULL, 
	"soilType" VARCHAR, 
	texture VARCHAR, 
	"pH" DOUBLE, 
	"pHMethod" VARCHAR, 
	"organicMatter" DOUBLE, 
	"seedbedQuality" VARCHAR, 
	"fertilizerRegime" VARCHAR, 
	notes VARCHAR, 
	PRIMARY KEY ("trialCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "soil" VALUES('PAGES-1','Luvisol','silty clay loam',6.8,'water 1:2.5',2.4,NULL,NULL,NULL);
CREATE TABLE "stagedUpload" (
	"keyHash" VARCHAR NOT NULL, 
	"trialCode" VARCHAR NOT NULL, 
	"actorKind" VARCHAR NOT NULL, 
	"actorName" VARCHAR, 
	"fileName" VARCHAR NOT NULL, 
	content BLOB NOT NULL, 
	"expiresAt" DATETIME NOT NULL, 
	PRIMARY KEY ("keyHash"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
CREATE TABLE "storeVersion" (
	version INTEGER NOT NULL, 
	PRIMARY KEY (version)
);
INSERT INTO "storeVersion" VALUES(24);
CREATE TABLE target (
	"trialCode" VARCHAR NOT NULL, 
	"targetCode" VARCHAR NOT NULL, 
	ordinal INTEGER NOT NULL, 
	name VARCHAR NOT NULL, 
	kind VARCHAR NOT NULL, 
	"scientificName" VARCHAR, 
	"eppoCode" VARCHAR, 
	PRIMARY KEY ("trialCode", "targetCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "target" VALUES('PAGES-1','SEPT',0,'Septoria leaf blotch','disease','Zymoseptoria tritici','SEPTTR');
CREATE TABLE "taskRun" (
	"runID" INTEGER NOT NULL, 
	"taskName" VARCHAR NOT NULL, 
	"requestedBy" VARCHAR NOT NULL, 
	"requestedAt" DATETIME NOT NULL, 
	"startedAt" DATETIME, 
	"finishedAt" DATETIME, 
	state VARCHAR NOT NULL, 
	summary TEXT, 
	output TEXT NOT NULL, 
	host VARCHAR, 
	"schedulerProcessID" INTEGER, 
	"processID" INTEGER, 
	PRIMARY KEY ("runID"), 
	FOREIGN KEY("taskName") REFERENCES "scheduledTask" (name) ON DELETE CASCADE
);
CREATE TABLE treatment (
	"trialCode" VARCHAR NOT NULL, 
	"treatmentCode" VARCHAR NOT NULL, 
	ordinal INTEGER NOT NULL, 
	name VARCHAR NOT NULL, 
	role VARCHAR, 
	"factorLevels" TEXT NOT NULL, 
	PRIMARY KEY ("trialCode", "treatmentCode"), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "treatment" VALUES('PAGES-1','F0N1',0,'No fungicide, 120 N','otherControl','{"F": "F0", "N": "N1"}');
INSERT INTO "treatment" VALUES('PAGES-1','F0N2',1,'No fungicide, 180 N','otherControl','{"F": "F0", "N": "N2"}');
INSERT INTO "treatment" VALUES('PAGES-1','F1N1',2,'Program, 120 N','test','{"F": "F1", "N": "N1"}');
INSERT INTO "treatment" VALUES('PAGES-1','F1N2',3,'Program, 180 N','test','{"F": "F1", "N": "N2"}');
INSERT INTO "treatment" VALUES('yatesOats1935','goldenRain',0,'Golden Rain',NULL,'{}');
INSERT INTO "treatment" VALUES('yatesOats1935','marvellous',1,'Marvellous',NULL,'{}');
INSERT INTO "treatment" VALUES('yatesOats1935','victory',2,'Victory',NULL,'{}');
CREATE TABLE "treatmentLine" (
	"trialCode" VARCHAR NOT NULL, 
	"treatmentCode" VARCHAR NOT NULL, 
	ordinal INTEGER NOT NULL, 
	product VARCHAR NOT NULL, 
	kind VARCHAR, 
	"formulationType" VARCHAR, 
	"activeSubstances" TEXT NOT NULL, 
	"rateValue" DOUBLE NOT NULL, 
	"rateUnit" VARCHAR NOT NULL, 
	"rateBasis" VARCHAR NOT NULL, 
	"applicationCodes" TEXT NOT NULL, 
	PRIMARY KEY ("trialCode", "treatmentCode", ordinal), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "treatmentLine" VALUES('PAGES-1','F1N1',0,'Fungicide X','fungicide','SC','[{"name": "azoxystrobin", "concentration": {"value": 200.0, "unit": "g/L"}}, {"name": "difenoconazole", "concentration": {"value": 125.0, "unit": "g/L"}}]',1.0,'L/ha','formulatedProduct','["A", "B"]');
INSERT INTO "treatmentLine" VALUES('PAGES-1','F1N1',1,'Adjuvant A','adjuvant',NULL,'[]',0.5,'L/ha','formulatedProduct','["A"]');
INSERT INTO "treatmentLine" VALUES('PAGES-1','F1N2',0,'Fungicide X','fungicide',NULL,'[]',0.2,'kg/ha','activeSubstance','["B"]');
CREATE TABLE trial (
	"trialCode" VARCHAR NOT NULL, 
	"placeID" INTEGER, 
	"closedOn" DATE, 
	"documentBytes" BIGINT NOT NULL, 
	title VARCHAR NOT NULL, 
	crop VARCHAR NOT NULL, 
	season VARCHAR NOT NULL, 
	site VARCHAR NOT NULL, 
	objective VARCHAR NOT NULL, 
	investigator VARCHAR, 
	organization VARCHAR, 
	"schemaVersion" VARCHAR NOT NULL, 
	"designType" VARCHAR NOT NULL, 
	replications INTEGER NOT NULL, 
	"randomizationMethod" VARCHAR NOT NULL, 
	"randomizationSeed" INTEGER, 
	"firstBlockInTreatmentOrder" BOOLEAN NOT NULL, 
	"checkArrangement" VARCHAR NOT NULL, 
	"mainPlotFactor" VARCHAR, 
	"subPlotFactor" VARCHAR, 
	PRIMARY KEY ("trialCode"), 
	FOREIGN KEY("placeID") REFERENCES place ("placeID")
);
INSERT INTO "trial" VALUES('PAGES-1',3,NULL,8080,'Fungicide by nitrogen on winter wheat','Winter wheat','2025','North Field','Septoria control at two nitrogen levels','A. Researcher','Research Station','0.15.0','rcbd',3,'sha256FisherYates1',77,1,'imbricated',NULL,NULL);
INSERT INTO "trial" VALUES('yatesOats1935',3,'2026-11-30',5357,'Yates oat variety trial','Oats','1935','Rothamsted','Compare grain yield of three oat varieties','F. Yates',NULL,'0.15.0','rcbd',6,'sha256FisherYates1',1,0,'none',NULL,NULL);
CREATE TABLE weather (
	"trialCode" VARCHAR NOT NULL, 
	date DATE NOT NULL, 
	"rainfallValue" DOUBLE, 
	"rainfallUnit" VARCHAR, 
	"irrigationValue" DOUBLE, 
	"irrigationUnit" VARCHAR, 
	"minimumTemperatureValue" DOUBLE, 
	"minimumTemperatureUnit" VARCHAR, 
	"maximumTemperatureValue" DOUBLE, 
	"maximumTemperatureUnit" VARCHAR, 
	notes VARCHAR, 
	PRIMARY KEY ("trialCode", date), 
	FOREIGN KEY("trialCode") REFERENCES trial ("trialCode") ON DELETE CASCADE
);
INSERT INTO "weather" VALUES('PAGES-1','2025-05-19',0.0,'mm',NULL,NULL,6.5,'C',18.0,'C',NULL);
INSERT INTO "weather" VALUES('PAGES-1','2025-05-20',4.2,'mm',NULL,NULL,NULL,NULL,NULL,NULL,'Showers after noon');
CREATE TABLE "workloadRule" (
	"ruleName" VARCHAR NOT NULL, 
	issuer VARCHAR NOT NULL, 
	"claimsJSON" TEXT NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	"certificateAuthority" VARCHAR, 
	"createdAt" DATETIME NOT NULL, 
	PRIMARY KEY ("ruleName")
);
CREATE INDEX "ix_replayClaim_expiresAt" ON "replayClaim" ("expiresAt");
CREATE INDEX "providerSessionByID" ON "providerSession" ("providerName", "sessionID");
CREATE INDEX "providerSessionBySubject" ON "providerSession" ("providerName", subject);
CREATE INDEX "taskRunByState" ON "taskRun" (state);
CREATE INDEX "taskRunByTask" ON "taskRun" ("taskName", "requestedAt");
CREATE INDEX "ix_stagedUpload_expiresAt" ON "stagedUpload" ("expiresAt");
CREATE INDEX "receivedFileByTrial" ON "receivedFile" ("trialCode", "fileID");
COMMIT;
