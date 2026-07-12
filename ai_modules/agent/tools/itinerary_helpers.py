# 行程规划辅助函数：打分、距离、聚类、坐标解析
import math


# 6:4 加权打分：历史总人次(60%) + 环比增长率(40%)
def score_pois(pois):
    if not pois:
        return

    #遍历所有景点找到最大历史访问总人次、最大环比增长率准备做归一化
    hist_max = 0
    growth_max = 0

    for p in pois:
        h = p.get("hist_total", 0) or 0
        if h > hist_max:
            hist_max = h

        g = p.get("growth_pct", 0)
        if g > growth_max:
            growth_max = g

    if growth_max == 0:
        growth_max = 1

    #归一化、进行打分
    for p in pois:
        hist = p.get("hist_total") or 0
        growth = p.get("growth_pct") or 0

        #归一化处理
        if hist_max > 0:
            hist_norm = hist / hist_max
        else:
            hist_norm = 0

        growth_norm = growth / growth_max

        p["score"] = round(0.6 * hist_norm + 0.4 * growth_norm, 3)
        p["hist_total"] = int(hist)
        p["growth_pct"] = float(growth)


# Haversine 距离 (km)
def haversine(lat1, lng1, lat2, lng2):
    R = 6371.0          #地球半径

    #角度转弧度
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)

    #核心公式：a = sin²(Δlat/2) + cos(lat1) × cos(lat2) × sin²(Δlng/2)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlng / 2) ** 2)

    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


# 贪心聚类：按 Haversine 距离分组，返回 {day_index: [name, ...]}
def cluster_pois(pois, days):
    if not pois or days <= 0:
        return {}

    #防御，过滤出正确景点信息
    valid = []
    for p in pois:
        lat = p.get("latitude")
        lng = p.get("longitude")
        if lat is None or lng is None:
            continue
        if isinstance(lat, float) and math.isnan(lat):
            continue
        if isinstance(lng, float) and math.isnan(lng):
            continue
        valid.append(p)

    n = len(valid)

    #只有0或1个坐标信息时没有分类意义，全部放到第一天里
    if n < 2:
        result = {}
        for p in pois:
            name = p["name"]
            if 0 not in result:     #创建第一天的key，放入地名
                result[0] = []
            result[0].append(name)
        return result

    clusters = {}       #景点信息字典{0:[], 1:[], ...}
    centroids = {}      #每组中心经纬度信息字典{0:(,), 1:(,), ...}
    #根据天数和可玩景点的最小值确认聚类个数以及种子景点
    for i in range(min(days, n)):
        clusters[i] = [valid[i]]
        centroids[i] = (valid[i]["latitude"], valid[i]["longitude"])

    #对剩余景点做聚类
    for i in range(min(days, n), n):
        p = valid[i]
        best_c = 0              #占位，当前找到的最近聚类编号
        best_d = float("inf")   #占位，当前找到的最近距离

        #针对刚刚选定的种子景点进行聚类
        for c in range(days):
            d = haversine(p["latitude"], p["longitude"],
                          centroids[c][0], centroids[c][1])
            #对更近的进行占位符替换
            if d < best_d:
                best_d = d
                best_c = c

        #选择最近的种子景点进行追加
        clusters[best_c].append(p)

        #合并本组的经纬度列表，重算此分组的中心
        lats = [x["latitude"] for x in clusters[best_c]]
        lngs = [x["longitude"] for x in clusters[best_c]]
        centroids[best_c] = (sum(lats) / len(lats), sum(lngs) / len(lngs))

    #格式化输出
    result = {}
    for k, v in clusters.items():
        result[k] = [p["name"] for p in v]
    return result
