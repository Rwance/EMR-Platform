"""43 号（封闭四边形）轨迹重建：归集入区段 -> 拟合封闭形状 -> 沿边匀速补点。

算法（方式 B，用户 2026-11-29 定）：
  1. 归集：用 seg_in_r43 筛出入区段，合并成一轮点集，按时间排序。
  2. 拟合封闭四边形（4 边直线拟合求交）：
     a. 方向直方图主峰定两条正交边方向，作为分组种子；
     b. 每个点按"到哪条边最近"分到 4 组（上/下/左/右）；
     c. 每组各自 RANSAC 拟合直线（方向被约束为正交方向之一）；
     d. 相邻直线两两求交 -> 4 角点，构成封闭四边形（不强制直角）。
  3. 沿边匀速补点：
     s(t) = s0 + v̄·(t - t0)，v̄ = 整圈总路程 / 总时间，
     对缺失时间段（相邻观测间隔 > GAP）生成补点。

非矩形轮（28-下午三，豆形/不规则环）改用拐点聚类 + 沿轮廓匀速补点。

目标轮次：28-下午一 / 28-下午二 / 28-下午三 / 29-上午二（43 号实际出现的 4 轮）。
"""
from __future__ import annotations

import numpy as np

from .regions import R43_XMIN, R43_XMAX, R43_YMIN, R43_YMAX, seg_in_r43

GAP = 10.0   # 补点阈值：相邻观测间隔 > GAP 秒视为缺失

# 43 号出现的轮次
R43_ROUND_NAMES = ('28-下午一', '28-下午二', '28-下午三', '29-上午二')

# 轮次 -> 重建模式：'rect' 矩形轮（方式 B），'cluster' 非矩形轮（拐点聚类）
ROUND_MODE = {
    '28-下午一': 'rect',
    '28-下午二': 'rect',
    '28-下午三': 'cluster',
    '29-上午二': 'rect',
}


# ---------------------------------------------------------------------------
# 工具：四边形几何
# ---------------------------------------------------------------------------
def _intersect(line_a, line_b):
    """两条直线 (nx, ny, c) 求交，返回 np.array([x, y]) 或 None。"""
    if line_a is None or line_b is None:
        return None
    nx1, ny1, c1 = line_a
    nx2, ny2, c2 = line_b
    det = nx1 * ny2 - nx2 * ny1
    if abs(det) < 1e-12:
        return None
    x = (-c1 * ny2 + c2 * ny1) / det
    y = (nx1 * (-c2) - nx2 * (-c1)) / det
    return np.array([x, y])


def _ransac_line(xy, direction, n_iter: int = 200, thr: float = 15.0):
    """RANSAC 拟合一条"方向约束为 direction"的直线，返回 (nx, ny, c, mask)。

    直线方向被约束为 direction（单位向量），仅估计位置参数 c。
    """
    n = len(xy)
    if n < 2:
        return None
    ex, ey = direction
    nx, ny = -ey, ex
    norm = float(np.hypot(nx, ny))
    if norm < 1e-9:
        return None
    nx, ny = nx / norm, ny / norm

    cs = -(nx * xy[:, 0] + ny * xy[:, 1])

    best_c = float(cs[0])
    best_cnt = -1
    best_mask = None
    rng = np.random.default_rng(42)
    n_sample = min(n, n_iter)
    idxs = rng.choice(n, size=n_sample, replace=False) if n_sample < n else np.arange(n)
    for ci in idxs:
        c0 = float(cs[ci])
        mask = np.abs(nx * xy[:, 0] + ny * xy[:, 1] + c0) < thr
        cnt = int(mask.sum())
        if cnt > best_cnt:
            best_cnt, best_c, best_mask = cnt, c0, mask
    if best_mask is not None and best_mask.sum() > 0:
        best_c = float(np.median(cs[best_mask]))
        best_mask = np.abs(nx * xy[:, 0] + ny * xy[:, 1] + best_c) < thr
    return (nx, ny, best_c, best_mask)


def _pca_directions(xy):
    """PCA 定主方向（退化兜底），返回 (e1, e2) 两主方向。"""
    c = np.median(xy, axis=0)
    d = xy - c
    cov = d.T @ d / len(xy)
    _, v = np.linalg.eigh(cov)
    return v[:, -1], v[:, -2]


def _estimate_axis_directions(xy, t_arr):
    """方向直方图主峰估计矩形两条边方向（返回 e1, e2 正交）。"""
    order = np.argsort(t_arr)
    xys = xy[order]
    dx = np.diff(xys[:, 0])
    dy = np.diff(xys[:, 1])
    length = np.hypot(dx, dy)
    ok = length > 1.0
    dx, dy = dx[ok], dy[ok]
    if len(dx) < 3:
        return _pca_directions(xy)
    ang = np.degrees(np.arctan2(dy, dx))
    ang = np.where(ang < 0, ang + 180.0, ang)
    hist, edges = np.histogram(ang, bins=90, range=(0, 180))
    h = hist.astype(float)
    a1 = edges[np.argmax(h)] + 1.0
    a2_candidate = (a1 + 90.0) % 180.0
    best_a2 = a2_candidate
    best_val = -1
    for off in range(-20, 21):
        a = (a2_candidate + off) % 180
        bi = min(int(a // 2), len(h) - 1)
        if h[bi] > best_val:
            best_val, best_a2 = h[bi], a
    e1 = np.array([np.cos(np.radians(a1)), np.sin(np.radians(a1))])
    e2 = np.array([-e1[1], e1[0]])
    return e1, e2


def _two_cluster_split(vals):
    """沿一维投影做 k=2 均值切分，返回 0/1 标签。"""
    m1 = float(np.percentile(vals, 25))
    m2 = float(np.percentile(vals, 75))
    for _ in range(20):
        lab = np.where(np.abs(vals - m1) <= np.abs(vals - m2), 0, 1)
        if (lab == 0).sum() == 0 or (lab == 1).sum() == 0:
            break
        m1 = float(vals[lab == 0].mean())
        m2 = float(vals[lab == 1].mean())
    return lab


def fit_quadrilateral(pts, thr: float = 15.0, n_iter: int = 200):
    """4 边直线拟合求交（RANSAC），返回 (vertices, edges, inlier_idx)。

    vertices: (4,2) 角点（逆时针）；edges: list of (nx,ny,c)；inlier_idx: 内点掩码。
    """
    xy = np.array([[p['x'], p['y']] for p in pts], dtype=float)
    n = len(xy)
    t_arr = np.array([p['t_ms'] for p in pts], dtype=float)

    e1, e2 = _estimate_axis_directions(xy, t_arr)
    c = np.median(xy, axis=0)
    d = xy - c

    u = d @ e1
    vv = d @ e2

    lab_u = _two_cluster_split(u)
    lab_v = _two_cluster_split(vv)

    edge_sets = [
        (xy[lab_u == 0], e2),   # 左竖边
        (xy[lab_u == 1], e2),   # 右竖边
        (xy[lab_v == 0], e1),   # 下横边
        (xy[lab_v == 1], e1),   # 上横边
    ]
    edges = []
    for sub, direction in edge_sets:
        res = _ransac_line(sub, direction, n_iter=n_iter, thr=thr)
        edges.append(None if res is None else (res[0], res[1], res[2]))

    # 边重排成环：left, bottom, right, top
    edges_ring = [edges[0], edges[2], edges[1], edges[3]]
    verts = []
    for i in range(4):
        pv = _intersect(edges_ring[i], edges_ring[(i + 1) % 4])
        verts.append(pv if pv is not None else np.array([0.0, 0.0]))
    verts = np.array(verts)

    inlier_idx = np.zeros(n, dtype=bool)
    for ed in edges:
        if ed is None:
            continue
        nx, ny, cc = ed
        inlier_idx |= (np.abs(nx * xy[:, 0] + ny * xy[:, 1] + cc) < thr)

    return verts, edges_ring, inlier_idx


def sort_vertices_ccw(verts):
    """按质心极角排序成逆时针（闭合环）。"""
    c = verts.mean(axis=0)
    ang = np.arctan2(verts[:, 1] - c[1], verts[:, 0] - c[0])
    return verts[np.argsort(ang)]


# ---------------------------------------------------------------------------
# 拐点聚类（非矩形轮）
# ---------------------------------------------------------------------------
def detect_corners(xy, ang_th: float = 35.0, turn_win: int = 7,
                   smooth: int = 5, outlier_k: float = 2.5):
    """方向突变检测拐点 + 绕质心极角排序成封闭多边形，返回 (M,2) 顶点。"""
    n = len(xy)
    if n < 4:
        return xy
    c = np.median(xy, axis=0)
    dist = np.hypot(xy[:, 0] - c[0], xy[:, 1] - c[1])
    med = float(np.median(dist))
    keep = dist <= outlier_k * med
    xyk = xy[keep]
    if len(xyk) < 4:
        return xy

    k = np.ones(smooth) / smooth
    pad = smooth // 2
    xs = np.convolve(np.pad(xyk[:, 0], pad, mode='edge'), k, mode='valid')[:len(xyk)]
    ys = np.convolve(np.pad(xyk[:, 1], pad, mode='edge'), k, mode='valid')[:len(xyk)]

    ang = np.degrees(np.arctan2(np.gradient(ys), np.gradient(xs)))
    turn = np.zeros(len(xyk))
    for i in range(turn_win, len(xyk) - turn_win):
        da = np.diff(np.unwrap(np.radians(ang[i - turn_win:i + turn_win])))
        turn[i] = abs(float(np.degrees(da.sum())))

    corners = []
    for i in range(1, len(xyk) - 1):
        if turn[i] > ang_th and turn[i] >= turn[i - 1] and turn[i] >= turn[i + 1]:
            corners.append(xyk[i])
    if len(corners) < 3:
        return xyk[[0, len(xyk) // 2, len(xyk) - 1]]

    corners = np.array(corners)
    cc = corners.mean(axis=0)
    angc = np.arctan2(corners[:, 1] - cc[1], corners[:, 0] - cc[0])
    corners = corners[np.argsort(angc)]
    merge_dist = 40.0
    merged = []
    for ci in corners:
        if not merged or np.hypot(*(ci - merged[-1])) > merge_dist:
            merged.append(ci)
        else:
            merged[-1] = (merged[-1] + ci) / 2
    merged = np.array(merged)
    if len(merged) >= 2 and np.hypot(*(merged[0] - merged[-1])) <= merge_dist:
        merged[0] = (merged[0] + merged[-1]) / 2
        merged = merged[:-1]
    return merged


def _contour_geom(contour):
    V = np.vstack([contour, contour[0]])
    seg = np.hypot(np.diff(V[:, 0]), np.diff(V[:, 1]))
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    return V, seg, cum, cum[-1]


def _point_at_contour(contour, s):
    V, seg, cum, total = _contour_geom(contour)
    s = s % total
    for i in range(len(cum) - 1):
        if s <= cum[i + 1] + 1e-9:
            frac = (s - cum[i]) / seg[i] if seg[i] > 1e-9 else 0.0
            return V[i] * (1 - frac) + V[i + 1] * frac
    return V[0]


def _project_to_contour(contour, x, y):
    V, seg, cum, _ = _contour_geom(contour)
    p = np.array([x, y])
    best_s, best_d = 0.0, float('inf')
    for i in range(len(cum) - 1):
        A, B = V[i], V[i + 1]
        AB = B - A
        L = float(np.hypot(*AB))
        if L < 1e-9:
            continue
        t = float(np.clip(np.dot(p - A, AB) / (L * L), 0, 1))
        d = float(np.hypot(*(p - (A + t * AB))))
        if d < best_d:
            best_d, best_s = d, cum[i] + t * L
    return best_s


# ---------------------------------------------------------------------------
# 矩形几何（沿周长弧长）
# ---------------------------------------------------------------------------
def _perimeter_and_arclen(verts):
    V = verts
    seg_len = []
    cum = [0.0]
    total = 0.0
    for i in range(4):
        L = float(np.hypot(*(V[(i + 1) % 4] - V[i])))
        seg_len.append(L)
        total += L
        cum.append(total)
    return total, np.array(cum), np.array(seg_len)


def _point_at_arclen(verts, s):
    total, cum, seg_len = _perimeter_and_arclen(verts)
    s = s % total
    for i in range(4):
        if s <= cum[i + 1] + 1e-9:
            frac = (s - cum[i]) / seg_len[i] if seg_len[i] > 1e-9 else 0.0
            return verts[i] * (1 - frac) + verts[(i + 1) % 4] * frac
    return verts[0]


def _project_to_arclen(verts, x, y):
    total, cum, seg_len = _perimeter_and_arclen(verts)
    best_s, best_d = 0.0, float('inf')
    p = np.array([x, y])
    for i in range(4):
        A, B = verts[i], verts[(i + 1) % 4]
        AB = B - A
        L = float(np.hypot(*AB))
        if L < 1e-9:
            continue
        t = float(np.clip(np.dot(p - A, AB) / (L * L), 0, 1))
        proj = A + t * AB
        d = float(np.hypot(p[0] - proj[0], p[1] - proj[1]))
        if d < best_d:
            best_d, best_s = d, cum[i] + t * L
    return best_s


def _unwrap_arclen(raw_s, total):
    """把 [0,total) 原始弧长解卷成单调递增累计弧长（跨圈 +total）。"""
    unwrapped = []
    lap = 0
    prev = None
    for s in raw_s:
        if prev is not None and (s - prev) < -total / 2.0:
            lap += 1
        unwrapped.append(s + lap * total)
        prev = s
    return np.array(unwrapped)


# ---------------------------------------------------------------------------
# 归集
# ---------------------------------------------------------------------------
def collect_r43(tracks):
    """该轮 43 号入区段合并后的点列表（按时间排序），每条 {t_ms, x, y}。"""
    pts = []
    for seg in tracks:
        if seg_in_r43(seg):
            for p in seg:
                pts.append({'t_ms': p['t_ms'], 'x': p['x'], 'y': p['y']})
    pts.sort(key=lambda p: p['t_ms'])
    return pts


def collect_r43_segments(tracks):
    """入区段列表，按起始时间排序，每段 (xy, t)。"""
    segs = []
    for seg in tracks:
        if seg_in_r43(seg):
            xy = np.array([[p['x'], p['y']] for p in seg], float)
            t = np.array([p['t_ms'] for p in seg], float)
            segs.append((xy, t))
    segs.sort(key=lambda st: st[1].min())
    return segs


# ---------------------------------------------------------------------------
# 重建
# ---------------------------------------------------------------------------
def _rebuild_rect(pts):
    verts_raw, _, inlier_idx = fit_quadrilateral(pts)
    verts = sort_vertices_ccw(verts_raw)
    total, _, _ = _perimeter_and_arclen(verts)

    order = np.argsort([p['t_ms'] for p in pts])
    pts_sorted = [pts[i] for i in order]
    inlier_sorted = inlier_idx[order]

    xy = np.array([[p['x'], p['y']] for p in pts_sorted], dtype=float)
    t_arr = np.array([p['t_ms'] for p in pts_sorted], dtype=float)
    path = 0.0
    for k in range(len(pts_sorted) - 1):
        if inlier_sorted[k] and inlier_sorted[k + 1]:
            path += float(np.hypot(xy[k + 1, 0] - xy[k, 0], xy[k + 1, 1] - xy[k, 1]))
    dt = (t_arr[-1] - t_arr[0]) / 1000.0
    v_avg = path / dt if dt > 1e-6 else 0.0

    raw_s = np.array([_project_to_arclen(verts, p['x'], p['y']) for p in pts_sorted])
    unwrapped = _unwrap_arclen(raw_s, total)

    fill_pts = []
    for k in range(len(pts_sorted) - 1):
        dt_pts = (t_arr[k + 1] - t_arr[k]) / 1000.0
        if dt_pts <= GAP:
            continue
        s_a, s_b = unwrapped[k], unwrapped[k + 1]
        n_step = int(round(dt_pts / 2.0))
        if n_step <= 0:
            continue
        for j in range(1, n_step + 1):
            frac = j / n_step
            t_fill = t_arr[k] + dt_pts * frac * 1000
            s_fill = s_a + (s_b - s_a) * frac
            x, y = _point_at_arclen(verts, s_fill)
            fill_pts.append({'t_ms': int(t_fill), 'x': float(x), 'y': float(y), 'fill': True})

    n_laps = unwrapped[-1] / total if total > 1e-9 else 0.0
    stats = {
        'n_obs': len(pts), 'n_fill': len(fill_pts), 'v_avg': v_avg,
        'perimeter': total, 'path': path, 'dt': dt, 'n_laps': n_laps,
    }
    return {'obs': pts_sorted, 'fill': fill_pts, 'verts': verts, 'stats': stats,
            'unwrapped': unwrapped, 'inlier': inlier_sorted, 'mode': 'rect'}


def _rebuild_cluster(tracks):
    segs = collect_r43_segments(tracks)
    # 去掉时间最早的一段（进入段）
    use = segs[1:] if len(segs) > 1 else segs
    if not use:
        return None
    xy = np.vstack([x for x, _ in use])
    t = np.concatenate([t for _, t in use])
    order = np.argsort(t)
    xy, t = xy[order], t[order]
    if len(xy) < 4:
        return None

    contour = detect_corners(xy)
    if len(contour) < 3:
        return None
    total = _contour_geom(contour)[-1]

    raw_s = np.array([_project_to_contour(contour, p[0], p[1]) for p in xy])
    unwrapped = []
    lap = 0
    prev = None
    for s in raw_s:
        if prev is not None and (s - prev) < -total / 2:
            lap += 1
        unwrapped.append(s + lap * total)
        prev = s
    unwrapped = np.array(unwrapped)

    fill_pts = []
    for k in range(len(xy) - 1):
        dt_pts = (t[k + 1] - t[k]) / 1000.0
        if dt_pts <= GAP:
            continue
        s_a, s_b = unwrapped[k], unwrapped[k + 1]
        n_step = int(round(dt_pts / 2.0))
        if n_step <= 0:
            continue
        for j in range(1, n_step + 1):
            frac = j / n_step
            t_fill = t[k] + dt_pts * frac * 1000
            s_fill = s_a + (s_b - s_a) * frac
            px, py = _point_at_contour(contour, s_fill)
            fill_pts.append({'t_ms': int(t_fill), 'x': float(px), 'y': float(py), 'fill': True})

    obs = [{'t_ms': int(t[i]), 'x': float(xy[i, 0]), 'y': float(xy[i, 1])}
           for i in range(len(xy))]
    n_laps = unwrapped[-1] / total if total > 1e-9 else 0.0
    path = float(np.hypot(np.diff(xy[:, 0]), np.diff(xy[:, 1])).sum())
    dt = (t[-1] - t[0]) / 1000.0
    v_avg = path / dt if dt > 1e-6 else 0.0
    stats = {
        'n_obs': len(obs), 'n_fill': len(fill_pts), 'v_avg': v_avg,
        'perimeter': total, 'path': path, 'dt': dt, 'n_laps': n_laps,
    }
    return {'obs': obs, 'fill': fill_pts, 'verts': contour, 'stats': stats,
            'unwrapped': unwrapped, 'inlier': np.ones(len(xy), dtype=bool),
            'mode': 'cluster'}


def rebuild_43(tracks, round_name: str):
    """对一轮执行 43 号完整重建，返回结果 dict 或 None。

    分流：矩形轮（方式 B 固定矩形+沿周长匀速循环），
    非矩形轮（去最早段 -> 拐点聚类 -> 沿轮廓匀速补点）。
    """
    pts = collect_r43(tracks)
    if len(pts) < 4:
        return None
    mode = ROUND_MODE.get(round_name, 'rect')
    if mode == 'rect':
        return _rebuild_rect(pts)
    return _rebuild_cluster(tracks)
