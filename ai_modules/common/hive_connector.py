"""Hive 连接器 — 复用 PySpark Session（宿主机）或 docker exec（容器内），避开 Windows SASL 问题"""
import os
import subprocess
import base64
import io
import pandas as pd

_HOST_SPARK = None


def _resolve_namenode():
    """检查宿主机能否解析 namenode"""
    import socket
    try:
        socket.gethostbyname("namenode")
        return True
    except socket.gaierror:
        return False


def _get_or_create_spark():
    """复用 PySpark Session（宿主机模式，需要 namenode 可解析）"""
    global _HOST_SPARK
    if _HOST_SPARK is not None:
        try:
            _HOST_SPARK.sparkContext
            return _HOST_SPARK
        except Exception:
            _HOST_SPARK = None

    from pyspark.sql import SparkSession
    _HOST_SPARK = (
        SparkSession.builder
        .appName("ai_agent")
        .master("local[2]")
        .enableHiveSupport()
        .config("spark.hadoop.hive.metastore.uris", "thrift://localhost:9083")
        .config("spark.sql.warehouse.dir", "hdfs://namenode:8020/warehouse")
        .config("spark.driver.memory", "1g")
        .getOrCreate()
    )
    return _HOST_SPARK


def query(sql: str) -> pd.DataFrame:
    """执行 Hive 查询，返回 Pandas DataFrame"""
    if _resolve_namenode():
        return _get_or_create_spark().sql(sql).toPandas()
    else:
        return _query_via_docker(sql)


def _query_via_docker(sql: str) -> pd.DataFrame:
    """通过 docker exec 在 spark-master 容器内执行查询（复用容器内 SparkSession）"""
    sql_b64 = base64.b64encode(sql.encode("utf-8")).decode("ascii")

    cmd = [
        "docker", "exec", "dw-spark-master", "bash", "-c",
        f"export PYSPARK_SUBMIT_ARGS='--master local[2] pyspark-shell' && "
        f"python /opt/hive_query_runner.py \"$(echo {sql_b64} | base64 -d)\""
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', timeout=120)
    if result.returncode != 0:
        # Extract meaningful error
        stderr_lines = (result.stderr or "").split("\n")
        error_lines = [l for l in stderr_lines
                       if "WARN" not in l and "INFO" not in l
                       and "Setting default" not in l and "NativeCodeLoader" not in l]
        error_msg = "\n".join(error_lines[-5:]) if error_lines else (result.stderr or "")
        raise RuntimeError(f"Docker query failed: {error_msg[:500]}")

    # Parse CSV output (filter Spark log lines)
    lines = (result.stdout or "").strip().split("\n")
    csv_lines = [l for l in lines
                 if not l.startswith("26/")
                 and "WARN" not in l
                 and "Setting default" not in l
                 and "NativeCodeLoader" not in l
                 and "setLogLevel" not in l
                 and "To adjust logging" not in l]
    csv_text = "\n".join(csv_lines)
    if not csv_text.strip():
        return pd.DataFrame()
    return pd.read_csv(io.StringIO(csv_text))


def table(name: str) -> pd.DataFrame:
    """读取整张 Hive 表，返回 Pandas DataFrame"""
    return query(f"SELECT * FROM {name}")


def table_count(name: str) -> int:
    """返回表的行数"""
    df = query(f"SELECT COUNT(*) AS cnt FROM {name}")
    return int(df["cnt"].values[0])


def list_tables(database: str = "ads") -> list:
    """列出数据库中所有表"""
    df = query(f"SHOW TABLES IN {database}")
    return df.iloc[:, 0].tolist()


def stop_spark():
    """关闭 SparkSession"""
    global _HOST_SPARK
    if _HOST_SPARK is not None:
        _HOST_SPARK.stop()
        _HOST_SPARK = None


if __name__ == "__main__":
    print(f"namenode resolvable: {_resolve_namenode()}")
    t0 = __import__("time").time()
    df = query("SELECT COUNT(*) AS cnt FROM ads.ads_user_portrait")
    print(f"Query 1: {df['cnt'].values[0]} rows in {__import__('time').time()-t0:.1f}s")
    t0 = __import__("time").time()
    df = query("SELECT COUNT(*) AS cnt FROM dwd.dwd_poi_info")
    print(f"Query 2: {df['cnt'].values[0]} rows in {__import__('time').time()-t0:.1f}s")
