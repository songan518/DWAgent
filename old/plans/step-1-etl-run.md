# Step 1 子计划：加载数据 + 跑通 ETL

## 目标

将旅游 CSV 加载到现有 Docker Hive/Spark 环境，跑通 ODS→DWD→DWS→ADS 全链路，验证各层产出。

## 前置检查

- [x] CSV 已复制到 `data/POIs_V2.csv` 和 `data/Visit_Sequences_V2.csv`
- [x] Docker 容器全在运行（dw-namenode, dw-hive-server2, dw-spark-master）
- [ ] PyHive 安装（宿主机需要连 HiveServer2）

## 执行步骤

### 1. 环境准备

```bash
pip install pyhive thrift pandas
```

### 2. CSV → HDFS

原 ETL 从 HDFS 读取 CSV。需要：
1. `docker cp` CSV 到 dw-namenode 容器
2. `hdfs dfs -put` 到 `/warehouse/travel/raw/`

原 ETL 脚本 `01_ods_load.py` 中用的是 `spark.read.csv("hdfs://...")` 还是直接读 Hive 外表？需要检查——如果是 Hive 外表（`STORED AS TEXTFILE LOCATION ...`），需要把 CSV 放到对应 HDFS 路径。

### 3. Hive DDL 建库建表

现有 DDL 在 `sql/` 目录下。需要在 Hive 中：
- 创建 travel 专用 database（travel_ods, travel_dwd, travel_dws, travel_ads）
- 执行 DDL 建表

注意：原 DDL 用 `create database ods` 不带前缀，可能需要加 `travel_` 前缀以区分于已有的 dw_* 库。

### 4. ETL 脚本适配

原脚本在 VM 中运行，关键配置：
- `master("yarn")` → Docker 中 YARN 可用，保持不变
- `thrift://node1:9083` → Docker 中 metastore hostname 是 `hive-metastore` 或直接用 IP
- HDFS 路径前缀可能需要调整

每个 ETL 脚本的 SparkSession 配置需要检查并适配。

### 5. 执行 ETL（顺序）

```
ODS: spark-submit etl/01_ods/01_ods_load.py
  ↓
DWD: spark-submit etl/02_dwd/01_dwd_poi_info.py
     spark-submit etl/02_dwd/02_dwd_user_travel_sequence_info.py
  ↓
DWS: spark-submit etl/03_dws/01_dws_user_travel_month.py
     spark-submit etl/03_dws/02_dws_attraction_travel_quarter.py
     spark-submit etl/03_dws/03_dws_city_travel_quarter.py
  ↓
ADS: spark-submit etl/04_ads/01_ads_user_portrait.py
     spark-submit etl/04_ads/02_ads_top50_attractions_last_year.py
     spark-submit etl/04_ads/03_ads_city_top_10_last_year.py
```

### 6. 验证

每层执行后检查行数和内容：
- ODS：`SELECT COUNT(*) FROM travel_ods.ods_user_travel_sequence` → ~68531
- ODS：`SELECT COUNT(*) FROM travel_ods.ods_poi_dim` → ~23737
- DWD：`SELECT COUNT(*) FROM travel_dwd.dwd_poi_info` → ~20000+
- DWD：`SELECT COUNT(*) FROM travel_dwd.dwd_user_travel_sequence_info`
- DWS：各表 COUNT + 抽样
- ADS：`SELECT * FROM travel_ads.ads_user_portrait LIMIT 10`

---

## 风险点

1. **Hostname 不匹配**：原 VM 用 `node1`，Docker 里是 `hive-metastore`、`namenode` 等
   - 解决：修改 ETL 脚本中的 hostname，或添加容器 hostname 映射
2. **YARN 资源**：Docker 中 YARN 资源可能有限（只有 1 worker）
   - 影响不大，数据量小（7万条）
3. **Hive 外表路径**：ODS 外表 `LOCATION` 需要指向 CSV 所在 HDFS 路径
   - 解决：上传 CSV 后修改 DDL 的 LOCATION 子句
