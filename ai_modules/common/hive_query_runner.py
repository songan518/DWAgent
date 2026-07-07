"""Hive 查询脚本 — 部署在 Spark 容器内，复用 SparkSession"""
import sys
import os
from pyspark.sql import SparkSession

# 复用 SparkSession（通过环境变量标记）
_SPARK = None


def get_spark():
    global _SPARK
    if _SPARK is not None:
        try:
            _SPARK.sparkContext
            return _SPARK
        except Exception:
            _SPARK = None

    _SPARK = (
        SparkSession.builder
        .appName("hive_query_runner")
        .master("local[2]")
        .enableHiveSupport()
        .config("spark.hadoop.hive.metastore.uris", "thrift://hive-metastore:9083")
        .config("spark.sql.warehouse.dir", "hdfs://namenode:8020/warehouse")
        .getOrCreate()
    )
    return _SPARK


if __name__ == "__main__":
    sql = sys.argv[1]
    spark = get_spark()
    try:
        df = spark.sql(sql).toPandas()
        print(df.to_csv(index=False))
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
