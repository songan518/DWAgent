"""Hive 连接器 — 通过 docker exec 在 spark-master 容器内执行查询，避开 Windows SASL 问题"""
import subprocess
import base64
import io
import pandas as pd


def query(sql: str) -> pd.DataFrame:
    """通过 docker exec 在 spark-master 容器内执行查询（复用容器内 SparkSession）"""
    sql_b64 = base64.b64encode(sql.encode("utf-8")).decode("ascii")

    cmd = [
        "docker", "exec", "dw-spark-master", "bash", "-c",
        f"export PYSPARK_SUBMIT_ARGS='--master yarn pyspark-shell' && "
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