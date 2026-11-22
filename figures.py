"""Regenerate the four publication figures from the downloaded BigQuery results."""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
ROOT=Path(__file__).resolve().parent
def make_figures():
    out=ROOT/"figures";out.mkdir(exist_ok=True)
    def table(n): return pd.read_csv(ROOT/"results"/(n+".csv"))
    plt.rcParams.update({"font.size":10,"axes.spines.top":False,"axes.spines.right":False,"axes.spines.left":False,"axes.spines.bottom":False,"axes.labelcolor":"#213746","xtick.color":"#405662","ytick.color":"#213746","font.family":"DejaVu Sans","savefig.facecolor":"white"})
    def bars(key,labels,values,fmt,color,xlabel):
        fig,ax=plt.subplots(figsize=(7.4,2.95),layout="constrained")
        y=np.arange(len(labels));ax.barh(y,values,color=color,height=.60);ax.set_yticks(y,labels);ax.invert_yaxis();ax.set_xlim(0,max(values)*1.24)
        for a,b in enumerate(values):ax.text(b+max(values)*.012,a,fmt(b),va="center",fontsize=10)
        ax.set_xlabel(xlabel);ax.grid(axis="x",alpha=.15);ax.set_axisbelow(True);ax.tick_params(length=0)
        if key=="q1":ax.xaxis.set_major_formatter(FuncFormatter(lambda v,_:f"{v/1000:.0f}k"))
        fig.savefig(out/(key+".png"),dpi=210);plt.close(fig)
    ranks=table("q1_top").sort_values("degree_rank").head(6)
    bars("q1",ranks.name,ranks.dependents,lambda n:f"{n:,}","#216982","Distinct direct dependent packages")
    e=table("q2_exposure").iloc[0]
    bars("q2",["Root itself","Direct dependency","Deeper dependency","Any layer"],[100*e[k]/e.denominator for k in ["root_self","direct","deep","any_layer"]],lambda n:f"{n:.2f}%",["#8c6b47","#397c94","#6c95a1","#20596d"],"Share of complete latest-release roots (%)")
    reach=table("q3_reach").dropna(subset=["cvss"])
    fig,ax=plt.subplots(figsize=(7.4,3.15),layout="constrained");ax.scatter(reach.cvss,reach.reached,s=10,alpha=.23,edgecolors="none",color="#14778b")
    ax.set_yscale("log");ax.set_ylim(.8,14500);ax.set_xlim(-.35,10.35);ax.set_xlabel("Maximum known CVSS v3 score across aliases");ax.set_ylabel("Downstream packages (log scale)");ax.grid(axis="y",alpha=.2);ax.set_axisbelow(True)
    fig.savefig(out/"q3.png",dpi=210);plt.close(fig)
    df=table("q4_changes").set_index("change_class").pairs; changed=df.drop("unchanged")
    bars("q4",["Removal only","Addition only","Both"],[changed[k] for k in ["reduced","introduced","mixed"]],lambda n:f"{n:,}",["#216982","#bb794d","#83949b"],"Release pairs with a changed advisory set")
if __name__=="__main__":make_figures()
