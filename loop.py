# 种群进化编排器：读审核通过的候选文件，静态护栏 → 并行回测 → 选择 → 写回种群 → 记账
# 生成由子 agent 完成（见 SKILL.md），本文件不生成候选；必须带 --candidates 运行
# 回测分两阶段：先轻量三项（20 日 IC、ICIR、覆盖率）筛选，入池的再算完整 15 项成绩单
# 相关性数值检验：候选与在池因子逐个算相关，最高 |相关| 超过 CORR_CAP 的不入池（反转版排除被替换的亲本）
# 并行用多进程：父进程只加载一次数据，fork 继承给 worker；Windows 上 spawn 由 worker 现场加载
# 运行顺序就是文件从上到下的顺序
import ast, gc, json, os, sys, time
from multiprocessing import get_context

import numpy as np

RUN = os.path.dirname(os.path.abspath(__file__))
BASE = RUN  # 仓库根目录：数据、pool.json 都在本目录下
sys.path.insert(0, RUN)

import engine_ext as engine
import bt_ext as bt

# 运行环境检查：回测一律用实验区 venv 的 python（带 pyarrow），缺失直接退出
try:
    import pyarrow  # noqa: F401
except ImportError:
    print("缺少 pyarrow，请用实验区 venv 的 python 运行：~/workspace/classic-screen-20261128/venv/bin/python")
    sys.exit(2)

# ============================================================
# 配置：一轮的参数（数值均为已定版计划里的建议值）
# ============================================================
POP_PATH = os.path.join(RUN, "population.json")
LEDGER_PATH = os.path.join(RUN, "ledger.jsonl")
POP_CAP = 60          # 在池上限
MIN_FRAC = 0.3        # 候选因子有值比例低于此值判不合格
OP_CAP = 15           # 候选公式总算子数上限
ROLL_WINDOW_MAX = 252  # 滚动窗口算子窗口上限（日）；delay/delta 移位不限
CORR_CAP = 0.95       # 候选与在池因子最高 |相关| 上限，超过不入池（与建池去重口径一致）
ROLL_WINDOW_OPS = {"ts_mean", "ts_sum", "ts_std", "ts_min", "ts_max", "ts_rank", "ts_corr",
                   "ts_median", "ts_skew", "ts_kurt", "ts_decay", "ts_count", "ts_argmax", "ts_argmin",
                   "ts_beta", "ema", "decay_linear", "ts_slope", "ts_product", "ts_quantile"}
N_WORKERS = max(1, min(4, os.cpu_count() or 1))  # 并行回测进程数（不超过 4）


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# 并行回测共用的宽表：fork 时 worker 继承父进程的；spawn 时 worker 用 _init_worker 现场加载
_WIDE = None


def _setup_engine():
    engine.LOAD_END = bt.LOAD_END
    engine.BASE = BASE
    for attr in dir(engine):
        if attr.endswith("_PATH"):
            setattr(engine, attr, os.path.join(BASE, "data", os.path.basename(getattr(engine, attr))))


def _init_worker():
    global _WIDE
    if _WIDE is None:
        _setup_engine()
        _WIDE = engine.load_wide()


def _dir_values(card, sign):
    v, w = card.get("IC均值"), card.get("ICIR")
    return (v * sign if v is not None else float("-inf"),
            w * sign if w is not None else float("-inf"))


def _passes_selection(ic, icir, sign, p_cards):
    """方向 IC 比较：返回 (是否通过, 候选方向 IC, 候选方向 ICIR, 亲本方向 IC, 亲本方向 ICIR)。
    父进程与 worker 共用同一份规则，只写一次。"""
    dic = ic * sign
    dicir = icir * sign if icir is not None else None
    bar = max(p_cards, key=lambda c: _dir_values(c, sign)[0])
    bar_dic, bar_dicir = _dir_values(bar, sign)
    ok = dicir is not None and dic > bar_dic and dicir >= bar_dicir
    return ok, dic, dicir, bar_dic, bar_dicir


def _sample_values(fac):
    """因子值抽样展平（每 5 日取一行）：相关性检验用，口径与 build_population 的展平 Pearson 一致，
    抽样只为省内存与时间，判重复足够。候选与在池因子同一切片同抽样，位置一一对应。"""
    return fac.iloc[::5].to_numpy(dtype=np.float32).ravel()


def _max_pool_corr(sample, pool_samples, exclude_id=None):
    """候选与在池因子逐个算相关，返回 (|相关| 最高者, 相关值, 因子编号)；无可比对象返回 (None, None)。"""
    best_corr, best_id = None, None
    x = sample.astype(float)
    for pid, ps in pool_samples.items():
        if pid == exclude_id:
            continue
        y = ps.astype(float)
        m = np.isfinite(x) & np.isfinite(y)
        if m.sum() >= 100 and np.std(x[m]) > 0 and np.std(y[m]) > 0:
            c = float(np.corrcoef(x[m], y[m])[0, 1])
            if best_corr is None or abs(c) > abs(best_corr):
                best_corr, best_id = c, pid
    return best_corr, best_id


def _score_one(job):
    """单个候选的回测（在 worker 进程跑）：求值 → 轻量三项 → 过选拔的再算完整成绩单。
    只返回数据，不打印；算不出的记失败，不让一条坏候选拖垮整轮。"""
    cid, formula, parents, sign, p_cards = job
    try:
        fac = engine.eval_formula(formula, _WIDE)
    except Exception as ex:
        return {"cid": cid, "ok": False, "reason": f"求值失败 {type(ex).__name__}"}
    fac = fac[(fac.index >= bt.SEG_START) & (fac.index <= bt.SEG_END)]
    if float(fac.notna().mean().mean()) < MIN_FRAC:
        return {"cid": cid, "ok": False, "reason": "有值比例过低"}
    try:
        light = bt.light_metrics(fac, _WIDE)
    except Exception as ex:
        return {"cid": cid, "ok": False, "reason": f"回测失败 {type(ex).__name__}"}
    ic, icir = light["IC均值"], light["ICIR"]
    sample = _sample_values(fac)
    if ic is None:
        card = bt.scorecard(fac, _WIDE)  # 无值也要留完整成绩单，与旧账本口径一致
        return {"cid": cid, "ok": True, "light": light, "card": card, "sample": sample,
                "outcome": "淘汰", "reason": "成绩单无值", "dic": None, "bar_dic": None}
    passed, dic, dicir, bar_dic, bar_dicir = _passes_selection(ic, icir, sign, p_cards)
    if not passed:
        return {"cid": cid, "ok": True, "light": light, "card": None, "sample": sample,
                "outcome": "淘汰",
                "reason": f"未优于亲本（亲本方向 IC {bar_dic:.4f} / 方向 ICIR {bar_dicir:.3f}，预期符号 {sign:+d}）",
                "dic": dic, "bar_dic": bar_dic}
    card = bt.scorecard(fac, _WIDE)
    return {"cid": cid, "ok": True, "light": light, "card": card, "sample": sample,
            "outcome": "入池", "dic": dic, "dicir": dicir, "bar_dic": bar_dic, "bar_dicir": bar_dicir}


# ============================================================
# 读种群：拿到在池因子和它们的成绩
# ============================================================
def load_population():
    with open(POP_PATH, encoding="utf-8") as f:
        pop = json.load(f)
    active = [e for e in pop["因子"] if e["状态"] == "在池"]
    return pop, active


# ============================================================
# 审核通过的候选：从 JSON 文件读（字段：亲本种群编号、方法、公式、预期符号、机制假设）
# ============================================================
def load_candidates(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ============================================================
# 主流程：一轮从头走到尾
# ============================================================
def main():
    if len(sys.argv) < 3 or sys.argv[1] != "--candidates":
        print("用法：python loop.py --candidates <候选文件>")
        sys.exit(2)
    pop, active = load_population()
    round_no = 1 + max(e["代数"] for e in pop["因子"])
    by_pid = {e["种群编号"]: e for e in pop["因子"]}
    log(f"第 {round_no} 轮开始：在池 {len(active)} 条")

    # 数据只加载一次，全轮共用（并行 worker 靠 fork 继承，Windows 上 spawn 由 worker 现场加载）
    global _WIDE
    _setup_engine()
    _WIDE = engine.load_wide()
    wide = _WIDE
    log(f"wide 加载完成 {wide['close'].shape}")

    cands = load_candidates(sys.argv[2])
    log(f"读入候选 {len(cands)} 条")
    row_by_idx = [None] * len(cands)  # 按原顺序记每条候选的判定行
    jobs = []       # 进回测的候选：(编号, 公式, 亲本, 预期符号, 亲本成绩单)
    job_meta = []   # 与 jobs 一一对应：(原序号, 判定行)
    admitted = []   # 本轮新入池条目

    # 第一阶段：静态护栏（父进程，不碰数据）
    for i, cand in enumerate(cands):
        cid = f"G{round_no}-{i + 1:02d}"
        parents = cand["亲本"]
        method, formula = cand["方法"], cand["公式"]
        parents_c = [by_pid[p]["经典编号"] for p in parents]
        row = {"轮次": round_no, "编号": cid, "亲本": parents, "亲本经典编号": parents_c,
               "方法": method, "公式": formula, "预期符号": cand.get("预期符号"),
               "机制假设": cand.get("机制假设", cand.get("依据")), "判定": None, "原因": None}

        # 护栏一：白名单
        ok, bad = engine.check_whitelist(formula)
        if not ok:
            row["判定"], row["原因"] = "不合格", f"超白名单 {bad}"
            row_by_idx[i] = row; log(f"{cid} 不合格：超白名单"); continue
        # 护栏二：复杂度（总算子数）
        n_ops = sum(1 for n in ast.walk(ast.parse(formula, mode="eval")) if isinstance(n, ast.Call))
        if n_ops > OP_CAP:
            row["判定"], row["原因"] = "不合格", f"算子数 {n_ops} 超上限 {OP_CAP}"
            row_by_idx[i] = row; log(f"{cid} 不合格：算子数 {n_ops}"); continue
        # 护栏三：滚动窗口上限（只查静态公式，不算数据）
        bad_window = None
        try:
            tree = ast.parse(formula, mode="eval")
        except Exception:
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id in ROLL_WINDOW_OPS and len(node.args) >= 2
                        and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, int)
                        and node.args[1].value > ROLL_WINDOW_MAX):
                    bad_window = (node.func.id, node.args[1].value)
                    break
        if bad_window is not None:
            row["判定"], row["原因"] = "不合格", f"滚动窗口超上限 {bad_window[0]}({bad_window[1]} 日 > {ROLL_WINDOW_MAX} 日)"
            row_by_idx[i] = row; log(f"{cid} 不合格：滚动窗口超上限"); continue
        # 护栏四：与种群公式字符串查重
        if any(e["公式"] == formula for e in pop["因子"]):
            row["判定"], row["原因"] = "不合格", "公式与种群已有条目完全相同"
            row_by_idx[i] = row; log(f"{cid} 不合格：公式重复"); continue
        # 通过静态护栏，进回测队列
        sign = cand.get("预期符号", 1) or 1
        p_cards = [by_pid[p]["成绩单_IS"] for p in parents]
        jobs.append((cid, formula, parents, sign, p_cards))
        job_meta.append((i, row))

    # 第二阶段：并行回测（先轻量三项筛，入池的再算完整成绩单）
    results = []
    if jobs:
        log(f"并行回测：{len(jobs)} 条候选，{N_WORKERS} 个进程")
        if N_WORKERS <= 1:
            results = [_score_one(j) for j in jobs]
        else:
            ctx = get_context("fork" if sys.platform != "win32" else "spawn")
            with ctx.Pool(N_WORKERS, initializer=_init_worker) as pool:
                results = pool.map(_score_one, jobs)

    # 第三阶段：判定与入池（父进程，按原顺序）
    # 相关性检验的比对集：在池因子的抽样因子值（本轮开始时的在池集合；本轮新入池者随入池加入比对集）
    pool_samples = {}
    if any(res["ok"] for res in results):
        for e in active:
            try:
                pf = engine.eval_formula(e["公式"], wide)
                pf = pf[(pf.index >= bt.SEG_START) & (pf.index <= bt.SEG_END)]
                pool_samples[e["种群编号"]] = _sample_values(pf)
            except Exception as ex:
                log(f"{e['种群编号']} 在池因子求值失败，相关性比对跳过：{type(ex).__name__}")
        log(f"相关性比对集就绪：在池 {len(pool_samples)} 条")
    for j, res in enumerate(results):
        i, row = job_meta[j]
        if not res["ok"]:
            row["判定"], row["原因"] = "不合格", res["reason"]
            row_by_idx[i] = row; log(f"{res['cid']} 不合格：{res['reason']}"); continue
        row["轻量指标_IS"] = res["light"]
        # 相关性数值检验：与在池因子逐个算相关，最高值记入账本；反转版排除被替换的亲本
        _methods = row["方法"] if isinstance(row["方法"], list) else [row["方法"]]
        _is_reversal = any(m.startswith("7 ") for m in _methods) and len(row["亲本"]) == 1
        max_corr, max_corr_id = _max_pool_corr(
            res["sample"], pool_samples, exclude_id=row["亲本"][0] if _is_reversal else None)
        row["池内最高相关"] = round(max_corr, 3) if max_corr is not None else None
        row["最高相关因子"] = max_corr_id
        if res["outcome"] == "淘汰":
            if res.get("card") is not None:
                row["成绩单_IS"] = res["card"]
            row["判定"], row["原因"] = "淘汰", res["reason"]
            row_by_idx[i] = row
            if res.get("dic") is None:
                log(f"{res['cid']} 淘汰：无值")
            else:
                log(f"{res['cid']} 淘汰：方向 IC {res['dic']:.4f} 未优于亲本 {res['bar_dic']:.4f}")
            continue
        # 过选拔但相关性超限：不入池（成绩单照常记入账本）
        if max_corr is not None and abs(max_corr) > CORR_CAP:
            row["成绩单_IS"] = res["card"]
            row["判定"] = "淘汰"
            row["原因"] = f"与池内因子 {max_corr_id} 相关 {max_corr:.3f}，超过上限 {CORR_CAP}，未入池"
            row_by_idx[i] = row
            log(f"{row['编号']} 淘汰：与 {max_corr_id} 相关 {max_corr:.3f} 超上限 {CORR_CAP}")
            continue
        # 入池
        card = res["card"]
        if card is None:  # 兜底：worker 没算全就父进程补算
            fac = engine.eval_formula(row["公式"], wide)
            fac = fac[(fac.index >= bt.SEG_START) & (fac.index <= bt.SEG_END)]
            card = bt.scorecard(fac, wide)
        entry = {"种群编号": row["编号"], "经典编号": None, "家族": "生成",
                 "公式": row["公式"], "亲本": row["亲本"], "方法": row["方法"],
                 "代数": round_no, "成绩单_IS": card, "状态": "在池",
                 "池内最高相关": row["池内最高相关"]}
        admitted.append(entry)
        pool_samples[row["编号"]] = res["sample"]  # 本轮新入池者加入比对集，后续候选也要与它比
        row["成绩单_IS"] = card
        row["判定"] = "入池"
        row_by_idx[i] = row
        log(f"{row['编号']} 入池：方向 IC {res['dic']:.4f} 方向 ICIR {res['dicir']:.3f}（亲本方向 IC {res['bar_dic']:.4f}）")
    ledger = [r for r in row_by_idx if r is not None]
    gc.collect()

    # 反转替换：入池者若是某亲本的纯反转，被反转的亲本退出（同一信息只留正向版）
    for a in admitted:
        _methods = a["方法"]
        if isinstance(_methods, str):
            _methods = [_methods]
        if any(m.startswith("7 ") for m in _methods) and len(a["亲本"]) == 1:
            p = by_pid[a["亲本"][0]]
            if p["状态"] == "在池":
                p["状态"] = "淘汰"
                pop.setdefault("淘汰记录", []).append(
                    {"编号": p["种群编号"], "轮次": round_no, "原因": f"被反转版 {a['种群编号']} 替代"})
                log(f"{p['种群编号']} 被反转版 {a['种群编号']} 替代，退出")

    # 种群上限：超限时按 IC 淘汰末位
    for a in admitted:
        pop["因子"].append(a)
    now_active = [e for e in pop["因子"] if e["状态"] == "在池"]
    while len(now_active) > POP_CAP:
        worst_e = min(now_active, key=lambda e: e["成绩单_IS"]["IC均值"])
        worst_e["状态"] = "淘汰"
        pop.setdefault("淘汰记录", []).append(
            {"编号": worst_e["种群编号"], "轮次": round_no, "原因": "种群超上限，按 IC 淘汰末位"})
        now_active.remove(worst_e)
        log(f"{worst_e['种群编号']} 超上限淘汰")

    # 写回种群与记账
    with open(POP_PATH, "w", encoding="utf-8") as f:
        json.dump(pop, f, ensure_ascii=False, indent=2, default=float)
    with open(LEDGER_PATH, "a", encoding="utf-8") as f:
        for row in ledger:
            f.write(json.dumps(row, ensure_ascii=False, default=float) + "\n")
        best = max(now_active, key=lambda e: e["成绩单_IS"]["IC均值"])
        summary = {"轮次": round_no, "汇总": True, "生成": len(cands),
                   "入池": sum(1 for r in ledger if r["判定"] == "入池"),
                   "在池总数": len(now_active),
                   "当前最优": {"编号": best["种群编号"], "IC": best["成绩单_IS"]["IC均值"]},
                   "累计回测": sum(1 for r in ledger if r.get("轻量指标_IS"))}
        f.write(json.dumps(summary, ensure_ascii=False, default=float) + "\n")
    log(f"第 {round_no} 轮结束：入池 {summary['入池']} 条，在池 {len(now_active)} 条，"
        f"当前最优 {best['种群编号']} IC {best['成绩单_IS']['IC均值']:.4f}")


if __name__ == "__main__":
    main()
