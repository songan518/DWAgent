"""
统一 ETL Runner：在一个 SparkSession 中顺序执行 ODS→DWD→DWS→ADS
避免反复创建和销毁 SparkSession 的开销
"""
import sys, time, os

from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql import Window

def init_spark():
    spark = SparkSession.builder.\
        appName("travel_etl_runner").\
        master("local[2]").\
        enableHiveSupport().\
        config("spark.hadoop.hive.metastore.uris", "thrift://hive-metastore:9083").\
        config("spark.sql.warehouse.dir", "hdfs://namenode:8020/warehouse").\
        getOrCreate()
    print(f"[OK] SparkSession started")
    return spark

def run_ods(spark):
    print("\n=== ODS: Loading CSV from HDFS ===")
    poi_path = "hdfs://namenode:8020/travel/ods/source/POIs_V2.csv"
    user_path = "hdfs://namenode:8020/travel/ods/source/Visit_Sequences_V2.csv"

    df_poi = spark.read.csv(poi_path, header=True, encoding="utf-8").\
        selectExpr(
        "Encrypted_ID AS poi_id", "Name_ZH AS name_zh", "Name_EN AS name_en",
        "City_ZH AS city_zh", "City_EN AS city_en",
        "Latitude_GCJ02 AS latitude", "Longitude_GCJ02 AS longitude",
        "Label_ZH AS label_zh", "Label_EN AS label_en"
    )
    df_poi.write.mode("overwrite").saveAsTable("ods.ods_poi_dim")
    print(f"  ODS POI: {df_poi.count()} rows")

    df_user = spark.read.csv(user_path, header=True, encoding="utf-8").\
        selectExpr(
        "Anonymized_Blog_ID AS blog_id", "Retrieval_Date AS retrieval_date",
        "Departure_Date AS departure_date", "Travel_Partners AS travel_partners",
        "Visit_Sequence AS visit_sequence"
    )
    df_user.write.mode("overwrite").saveAsTable("ods.ods_user_travel_sequence")
    print(f"  ODS User: {df_user.count()} rows")

def run_dwd(spark):
    print("\n=== DWD: Data Cleaning ===")

    # dwd_poi_info
    print("  DWD POI...")
    df = spark.table("ods.ods_poi_dim").select("poi_id", "name_zh", "city_zh", "label_zh",
                                                 "latitude", "longitude")
    df = df.dropna(subset=["poi_id", "name_zh", "city_zh"], how="any")
    df = df.withColumn("label_zh",
        F.when(F.trim(F.col("label_zh")) == "", F.lit(None)).otherwise(F.col("label_zh")))
    df = df.fillna(value="无标签", subset=["label_zh"])
    df = df.withColumn("label", F.split(F.col("label_zh"), ";"))
    df = df.withColumn("category",
        F.when(F.col("label_zh").rlike("乐园|游乐场|漂流|拓展|骑行|露营|欢乐谷|方特|主题体验"), "主题游乐")
        .when(F.col("label_zh").rlike("博物馆|美术馆|纪念馆|展览馆|科技馆|影视基地|故居|名人故居"), "文化场馆")
        .when(F.col("label_zh").rlike("古镇|古城|古建|古建筑|寺庙|石窟|园林|古村落|城墙|文物古迹|历史遗址|古战场|老城|文庙|道观"), "历史人文古迹")
        .when(F.col("label_zh").rlike("城市地标|地标建筑|城市标志建筑|高楼|摩天轮|网红打卡点"), "都市地标")
        .when(F.col("label_zh").rlike("公园|商圈|步行街|广场|绿地|城市公园"), "都市休闲")
        .when(F.col("label_zh").rlike("乡村|农庄|农家乐|采摘|田园|民俗村"), "乡村生态")
        .when(F.col("label_zh").rlike("山|河|江|湖|海|瀑布|草原|峡谷|海滩|海岛|红树林|温泉|生态|山水|风景|自然景观|湖泊|江河|溪流|湿地|森林|花海|赏花"), "自然风光")
        .when(F.col("label_zh") == "无标签", "未分类")
        .otherwise("其他景点"))
    df_final = df.select("poi_id", F.col("name_zh").alias("name"),
                         F.col("city_zh").alias("city"), "label", "category",
                         "latitude", "longitude")
    df_final.write.mode("overwrite").saveAsTable("dwd.dwd_poi_info")
    print(f"    Total: {df_final.count()} rows")

    # dwd_user_travel_sequence_info
    print("  DWD User...")
    df = spark.table("ods.ods_user_travel_sequence").select(
        "blog_id", "departure_date", "travel_partners", "visit_sequence")
    df = df.dropna(subset=["blog_id", "departure_date", "visit_sequence"])
    df = df.fillna(value="Unrecorded", subset=["travel_partners"])
    df = df.withColumn("travel_date",
        F.coalesce(F.to_date(F.col("departure_date"), "yyyy/M/d"),
                   F.to_date(F.col("departure_date"), "yyyy-MM-dd"),
                   F.to_date(F.col("departure_date"), "yyyyMMdd")))
    df = df.withColumn("travel_year", F.year(F.col("travel_date")))
    df = df.withColumn("travel_month", F.month(F.col("travel_date")))
    df = df.dropDuplicates(["blog_id", "travel_date", "visit_sequence"])
    df = df.filter((F.col("travel_year") >= 2011) & (F.col("travel_year") < 2022))
    df = df.withColumn("trip_id", F.concat_ws("_", F.col("blog_id"), F.col("departure_date")))
    df = df.withColumn("poi_id", F.explode(F.split(F.col("visit_sequence"), ";")))
    df = df.filter(F.trim(F.col("poi_id")) != "")
    df_final = df.select("blog_id", "trip_id", "travel_date", "travel_year",
                         "travel_month", "travel_partners", "poi_id")
    df_final.write.mode("overwrite").partitionBy("travel_year", "travel_month").\
        saveAsTable("dwd.dwd_user_travel_sequence_info")
    print(f"    Total: {df_final.count()} rows")

def run_dws(spark):
    print("\n=== DWS: Light Aggregation ===")

    # dws_user_travel_month
    print("  DWS User Month...")
    df_travel = spark.table("dwd.dwd_user_travel_sequence_info")
    df_poi = spark.table("dwd.dwd_poi_info").select("poi_id", "city", "category")
    df_joined = df_travel.join(F.broadcast(df_poi), on=["poi_id"], how="left").cache()

    df_base = df_joined.groupby("blog_id", "travel_year", "travel_month").agg(
        F.countDistinct("trip_id").alias("trip_total_cnt"),
        F.count("*").alias("total_spot_cnt"),
        F.min("travel_date").alias("first_trip_date"),
        F.max("travel_date").alias("last_trip_date"))

    for name, col in [("city", "city_visit_map"), ("category", "category_visit_map"),
                      ("travel_partners", "partner_visit_map")]:
        tmp = df_joined.groupby("blog_id", "travel_year", "travel_month", name).\
            agg(F.count("*").alias("cnt"))
        map_df = tmp.groupby("blog_id", "travel_year", "travel_month").agg(
            F.map_from_entries(F.collect_list(F.struct(name, "cnt"))).alias(col))
        df_base = df_base.join(map_df, on=["blog_id", "travel_year", "travel_month"], how="left")

    df_final = df_base.select("blog_id", "trip_total_cnt", "total_spot_cnt",
        "city_visit_map", "category_visit_map", "partner_visit_map",
        "first_trip_date", "last_trip_date", "travel_year", "travel_month")
    df_final.write.mode("overwrite").partitionBy("travel_year", "travel_month").\
        saveAsTable("dws.dws_user_travel_month")
    print(f"    Total: {df_final.count()} rows")
    df_joined.unpersist()

    # dws_attraction_travel_quarter
    print("  DWS Attraction Quarter...")
    df_travel = spark.table("dwd.dwd_user_travel_sequence_info")
    df_poi = spark.table("dwd.dwd_poi_info").select("poi_id", "name", "city", "category")
    df_joined = df_travel.join(F.broadcast(df_poi), on=["poi_id"], how="inner")
    df_joined = df_joined.withColumn("travel_quarter", F.ceil(F.col("travel_month") / 3)).cache()

    df_agg = df_joined.groupby("poi_id", "name", "city", "category", "travel_year", "travel_quarter").\
        agg(F.count("*").alias("visit_total_cnt"))

    df_partner_tmp = df_joined.groupby("poi_id", "travel_year", "travel_quarter", "travel_partners").\
        agg(F.count("*").alias("partner_visit_cnt"))
    df_partners_map = df_partner_tmp.groupby("poi_id", "travel_year", "travel_quarter").agg(
        F.map_from_entries(F.collect_list(F.struct("travel_partners", "partner_visit_cnt"))).alias("partner_map"))

    window_lag = Window.partitionBy("poi_id").orderBy("travel_year", "travel_quarter")
    df_with_prev = df_agg.select("poi_id", "travel_year", "travel_quarter", "visit_total_cnt").\
        withColumn("prev_visit_total_cnt", F.lag("visit_total_cnt", 1).over(window_lag)).\
        withColumn("visit_cnt_growth_rate",
            F.when((F.col("prev_visit_total_cnt").isNotNull()) & (F.col("prev_visit_total_cnt") > 0),
                F.round((F.col("visit_total_cnt") - F.col("prev_visit_total_cnt")) / F.col("prev_visit_total_cnt"), 4)
            ).otherwise(0)).\
        withColumn("is_hot_rising",
            F.when(F.col("prev_visit_total_cnt").isNull(), "无上期数据")
            .when(F.col("visit_cnt_growth_rate") > 0.3, "是").otherwise("否")).\
        select("poi_id", "travel_year", "travel_quarter", "visit_cnt_growth_rate", "is_hot_rising")

    df_final = df_agg.join(df_with_prev, on=["poi_id", "travel_year", "travel_quarter"], how="left").\
        join(df_partners_map, on=["poi_id", "travel_year", "travel_quarter"]).\
        select("poi_id", "name", "city", "category", "visit_total_cnt", "partner_map",
               "visit_cnt_growth_rate", "is_hot_rising", "travel_year", "travel_quarter")
    df_final.write.mode("overwrite").partitionBy("travel_year", "travel_quarter").\
        saveAsTable("dws.dws_attraction_travel_quarter")
    print(f"    Total: {df_final.count()} rows")
    df_joined.unpersist()

    # dws_city_travel_quarter
    print("  DWS City Quarter...")
    df_travel = spark.table("dwd.dwd_user_travel_sequence_info")
    df_poi = spark.table("dwd.dwd_poi_info").select("poi_id", "name", "city")
    df_joined = df_travel.join(F.broadcast(df_poi), on="poi_id", how="inner")
    df_joined = df_joined.withColumn("travel_quarter", F.ceil(F.col("travel_month") / 3))

    df_agg = df_joined.groupby("travel_year", "travel_quarter", "city").agg(
        F.count("trip_id").alias("visit_trip_cnt"),
        F.countDistinct("poi_id").alias("unique_attraction_cnt"))

    df_partner_tmp = df_joined.groupby("city", "travel_year", "travel_quarter", "travel_partners").\
        agg(F.count("*").alias("partner_visit_cnt"))
    df_partners_map = df_partner_tmp.groupby("city", "travel_year", "travel_quarter").agg(
        F.map_from_entries(F.collect_list(F.struct("travel_partners", "partner_visit_cnt"))).alias("partner_map"))

    window_lag_city = Window.partitionBy("city").orderBy("travel_year", "travel_quarter")
    df_with_prev = df_agg.select("city", "travel_year", "travel_quarter", "visit_trip_cnt").\
        withColumn("prev_visit_trip_cnt", F.lag("visit_trip_cnt", 1).over(window_lag_city)).\
        withColumn("visit_cnt_growth_rate",
            F.when((F.col("prev_visit_trip_cnt").isNotNull()) & (F.col("prev_visit_trip_cnt") > 0),
                F.round((F.col("visit_trip_cnt") - F.col("prev_visit_trip_cnt")) / F.col("prev_visit_trip_cnt"), 4)
            ).otherwise(0)).\
        withColumn("is_hot_rising",
            F.when(F.col("prev_visit_trip_cnt").isNull(), "无上期数据")
            .when(F.col("visit_cnt_growth_rate") > 0.3, "是").otherwise("否")).\
        select("city", "travel_year", "travel_quarter", "is_hot_rising", "visit_cnt_growth_rate")

    df_final = df_agg.join(df_partners_map, on=["city", "travel_year", "travel_quarter"], how="left").\
        join(df_with_prev, on=["city", "travel_year", "travel_quarter"], how="left").\
        select("city", "visit_trip_cnt", "unique_attraction_cnt", "partner_map",
               "visit_cnt_growth_rate", "is_hot_rising", "travel_year", "travel_quarter")
    df_final.write.mode("overwrite").partitionBy("travel_year", "travel_quarter").\
        saveAsTable("dws.dws_city_travel_quarter")
    print(f"    Total: {df_final.count()} rows")

def run_ads(spark):
    print("\n=== ADS: Application Layer ===")

    # ads_user_portrait
    print("  ADS User Portrait...")
    df_user = spark.table("dws.dws_user_travel_month").cache()

    df_base = df_user.groupby("blog_id").agg(
        F.sum("trip_total_cnt").alias("total_trips"),
        F.sum("total_spot_cnt").alias("total_spots"),
        F.max("last_trip_date").alias("last_trip_date"),
        F.countDistinct("travel_year").alias("active_years"))

    # favorite_city
    df_city = df_user.select("blog_id", F.explode("city_visit_map")).toDF("blog_id", "city", "cnt").\
        groupby("blog_id", "city").agg(F.sum("cnt").alias("total_cnt")).\
        withColumn("rank", F.dense_rank().over(Window.partitionBy("blog_id").orderBy(F.col("total_cnt").desc()))).\
        filter(F.col("rank") == 1).groupby("blog_id").agg(F.collect_list("city").alias("favorite_city"))

    # favorite_category
    df_cate = df_user.select("blog_id", F.explode("category_visit_map")).toDF("blog_id", "cate", "cnt").\
        groupby("blog_id", "cate").agg(F.sum("cnt").alias("total_cnt")).\
        withColumn("rank", F.dense_rank().over(Window.partitionBy("blog_id").orderBy(F.col("total_cnt").desc()))).\
        filter(F.col("rank") == 1).groupby("blog_id").agg(F.collect_list("cate").alias("favorite_category"))

    # favorite_partner
    df_partner = df_user.select("blog_id", F.explode("partner_visit_map")).toDF("blog_id", "partner", "cnt").\
        groupby("blog_id", "partner").agg(F.sum("cnt").alias("total_cnt")).\
        withColumn("rank", F.dense_rank().over(Window.partitionBy("blog_id").orderBy(F.col("total_cnt").desc()))).\
        filter(F.col("rank") == 1).groupby("blog_id").agg(F.collect_list("partner").alias("favorite_partner"))

    current_time = "2022-01-01"
    df_status = df_base.select("blog_id", "last_trip_date").\
        withColumn("days_since_last_trip", F.datediff(F.lit(current_time), F.col("last_trip_date"))).\
        withColumn("user_status", F.when(F.col("days_since_last_trip") > 365, "流失").otherwise("活跃")).\
        select("blog_id", "user_status")

    df_level = df_base.select("blog_id", "total_trips", "active_years").\
        withColumn("avg_trip_per_year",
            F.when(F.col("active_years") > 0, F.col("total_trips") / F.col("active_years")).otherwise(0)).\
        withColumn("user_level",
            F.when(F.col("avg_trip_per_year") >= 3, "高频")
            .when(F.col("avg_trip_per_year") >= 1, "中频").otherwise("低频")).\
        select("blog_id", "user_level")

    df_final = df_base.join(df_city, on="blog_id", how="left").\
        join(df_cate, on="blog_id", how="left").\
        join(df_partner, on="blog_id", how="left").\
        join(df_status, on="blog_id", how="left").\
        join(df_level, on="blog_id", how="left").\
        select("blog_id", "total_trips", "total_spots",
               "favorite_city", "favorite_category", "favorite_partner",
               "user_level", "user_status")
    df_final.write.mode("overwrite").saveAsTable("ads.ads_user_portrait")
    print(f"    Total: {df_final.count()} rows")
    df_user.unpersist()

    # ads_top50_attractions_last_year
    print("  ADS Top50 Attractions...")
    df_attraction = spark.table("dws.dws_attraction_travel_quarter").\
        filter(F.col("travel_year") == 2021).\
        withColumn("year_quarter", F.concat("travel_year", F.lit("Q"), "travel_quarter")).\
        withColumn("rank", F.row_number().over(
            Window.partitionBy("year_quarter").orderBy(F.col("visit_total_cnt").desc()))).\
        filter(F.col("rank") <= 50)

    df_partner_exploded = df_attraction.select("year_quarter", "poi_id", F.explode("partner_map")).\
        toDF("year_quarter", "poi_id", "partner", "cnt").\
        withColumn("rank_tmp", F.dense_rank().over(
            Window.partitionBy("year_quarter", "poi_id").orderBy(F.col("cnt").desc()))).\
        filter(F.col("rank_tmp") == 1).\
        groupby("year_quarter", "poi_id").agg(F.collect_list("partner").alias("top_partner"))

    df_final = df_attraction.join(df_partner_exploded, on=["year_quarter", "poi_id"], how="left").\
        select("year_quarter", "poi_id", "name", "city", "category",
               "visit_total_cnt", "top_partner", "rank", "is_hot_rising", "visit_cnt_growth_rate")
    df_final.write.mode("overwrite").saveAsTable("ads.ads_top50_attractions_last_year")
    print(f"    Total: {df_final.count()} rows")

    # ads_city_top10_last_year
    print("  ADS City Top10...")
    df_city = spark.table("dws.dws_city_travel_quarter").\
        filter(F.col("travel_year") == 2021).\
        withColumn("year_quarter", F.concat("travel_year", F.lit("Q"), "travel_quarter")).\
        withColumn("rank", F.row_number().over(
            Window.partitionBy("year_quarter").orderBy(F.col("visit_trip_cnt").desc()))).\
        filter(F.col("rank") <= 10)

    df_partner_exploded = df_city.select("year_quarter", "city", F.explode("partner_map")).\
        toDF("year_quarter", "city", "partner", "cnt").\
        withColumn("rank_tmp", F.dense_rank().over(
            Window.partitionBy("year_quarter", "city").orderBy(F.col("cnt").desc()))).\
        filter(F.col("rank_tmp") == 1).\
        groupby("year_quarter", "city").agg(F.collect_list("partner").alias("top_partner"))

    df_final = df_city.join(df_partner_exploded, on=["year_quarter", "city"], how="left").\
        select("year_quarter", "city", "visit_trip_cnt", "unique_attraction_cnt",
               "top_partner", "rank", "is_hot_rising")
    df_final.write.mode("overwrite").saveAsTable("ads.ads_city_top10_last_year")
    print(f"    Total: {df_final.count()} rows")

if __name__ == "__main__":
    t0 = time.time()
    spark = init_spark()
    try:
        run_ods(spark)
        run_dwd(spark)
        run_dws(spark)
        run_ads(spark)
        print(f"\n{'='*50}")
        print(f"ALL ETL COMPLETED in {time.time()-t0:.1f}s")
        print(f"{'='*50}")
    finally:
        spark.stop()
