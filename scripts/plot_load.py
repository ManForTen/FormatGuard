"""Aggregate recorded samples and render the four comparison charts offline."""
import argparse
import csv
import math
from pathlib import Path
from statistics import mean, median

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

LEVELS = [1, 5, 10]


def read(folder, file):
    with (folder / file).open() as source:
        return list(csv.DictReader(source))


def aggregate(folder):
    requests = read(folder, "requests.csv")
    trials = read(folder, "results.csv")
    totals = {}
    assert len(set(r["object_id"] for r in requests)) == len(requests)
    for metrics in read(folder, "resources.csv"):
        n, level = int(metrics["replicas"]), int(metrics["parallel"])

        def selected(r):
            return int(r["replicas"]) == n and int(r["parallel"]) == level and int(r["trial"]) > 0

        runs = list(filter(selected, trials))
        rows = list(filter(selected, requests))
        assert len(runs) == 3 and len(rows) == 72
        ms = sorted(float(r["ms"]) for r in rows if r["ms"])
        item = dict(replicas=n, parallel=level, sent=len(rows), completed=len(ms),
                    rps=len(ms)/sum(float(r["seconds"]) for r in runs),
                    mean_ms=mean(ms), p50_ms=median(ms), p95_ms=ms[math.ceil(0.95*len(ms))-1],
                    technical_pct=100*sum(r["outcome"] == "technical" for r in rows)/len(rows),
                    correct_pct=100*sum(r["outcome"] == "correct" for r in rows)/len(rows))
        for key in ["cpu_m", "ram_mib", "node_cpu_pct", "node_ram_mib"]:
            item[key] = float(metrics[key])
        totals[n, level] = item
    for level in LEVELS:
        left, right = totals[1, level], totals[3, level]
        for row in [left, right]:
            for key in ("rps", "mean_ms", "p50_ms", "p95_ms", "cpu_m", "ram_mib", "node_cpu_pct", "node_ram_mib"):
                label = "node_cpu" if key == "node_cpu_pct" else key
                row["delta_"+label+"_pct"] = (row[key]/left[key]-1)*100
    with (folder/"summary.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=totals[1, 1], lineterminator="\n")
        writer.writeheader()
        writer.writerows(totals.values())
    return totals


def chart(folder, data, name, title, series, note):
    fig, axes = plt.subplots(1, len(series), figsize=(11, 5.2), squeeze=False)
    fig.subplots_adjust(left=.075, right=.97, top=.74, bottom=.19, wspace=.23)
    fig.text(.05, .895, title, size=17, weight="bold", color="#122941")
    fig.text(.05, .82, note, size=10, color="#475d73")
    for ax, (metric, label) in zip(axes[0], series):
        for replicas, shift, color, legend in [(1, -.18, "#3157a3", "1 реплика"), (3, .18, "#008477", "3 реплики")]:
            vals = [data[replicas, c][metric] for c in LEVELS]
            bars = ax.bar([i+shift for i in range(3)], vals, .33, color=color, label=legend)
            ax.bar_label(bars, labels=[f"{v:.2f}" if v < 100 else f"{v:.1f}" for v in vals],
                         padding=4, color="#122941", fontsize=9)
        ax.set_ylim(0, ax.get_ylim()[1]*1.18)
        ax.set_xticks(range(3), LEVELS)
        ax.set_xlabel("Параллельные запросы", labelpad=9)
        ax.set_ylabel(label)
        ax.grid(axis="y", color="#dce4ec", linewidth=.7)
        ax.set_axisbelow(True)
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=5, colors="#475d73")
    fig.legend(*axes[0, 0].get_legend_handles_labels(), loc="lower center", ncol=2, frameon=False)
    fig.savefig(folder/(name+".png"), dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    data = aggregate(folder)
    chart(folder, data, "throughput", "Пропускная способность приложения",
          [("rps", "Запросов в секунду")], "72 ответа на сумму длительностей трёх серий без пауз между ними")
    chart(folder, data, "latency", "Сквозное время ответа Django",
          [("mean_ms", "Среднее, мс"), ("p95_ms", "P95, мс")], "По 72 запроса на каждое сочетание нагрузки и числа реплик")
    chart(folder, data, "cpu", "Загрузка CPU", [("cpu_m", "Guard, мCPU"), ("node_cpu_pct", "Узел, %")],
          "Сумма по репликам Guard и средняя загрузка Linux-узла за 60 секунд")
    chart(folder, data, "ram", "Потребление оперативной памяти",
          [("ram_mib", "Guard, МиБ"), ("node_ram_mib", "Узел, МиБ")],
          "Средний рабочий набор всех реплик Guard и занятая память Linux-узла за 60 секунд")
