"""Explicit, unverified local noise model; never changes the 3 dB decision rule."""
import numpy as np
from scipy.ndimage import median_filter,uniform_filter1d
from scipy.special import gammainc
from scipy.stats import gamma

NOISE_CONFIG={'version':'local-gamma-1','window_bins':129,'iterations':3,'clip_probability':0.995,'min_support_fraction':0.25,'parameter_basis':'engineering_initialization_not_real_calibration'}

def estimate(mean_linear,valid,n_averages,config=None):
    cfg={**NOISE_CONFIG,**(config or {})};p=np.asarray(mean_linear,float);good=np.asarray(valid,bool)&np.isfinite(p)&(p>0)
    w=int(cfg['window_bins'])
    if w<5 or w>2049 or w%2==0:raise ValueError('噪声邻域须为5—2049的奇数')
    if not 1<=cfg['iterations']<=10 or not .9<cfg['clip_probability']<1:raise ValueError('噪声估计参数越界')
    if not good.any():return np.full(p.shape,np.nan),{'method':cfg['version'],'support_fraction':0.,'quality':80,'configuration':cfg}
    k=max(1.,float(n_averages));mid=float(np.median(p[good]));base=median_filter(np.where(good,p,mid),size=w,mode='nearest')/gamma.ppf(.5,a=k,scale=1/k)
    cutoff=gamma.ppf(cfg['clip_probability'],a=k,scale=1/k)
    # E[X | X<=c*mean] / mean for Gamma(k, scale=1/k).
    bias=gammainc(k+1,k*cutoff)/gammainc(k,k*cutoff)
    for _ in range(int(cfg['iterations'])):
        accepted=good&(p<=base*cutoff);n=uniform_filter1d(accepted.astype(float),size=w,mode='nearest')
        sums=uniform_filter1d(np.where(accepted,p,0.),size=w,mode='nearest')
        base=np.divide(sums,n*bias,out=base.copy(),where=n>0)
    support=good&(n>=cfg['min_support_fraction'])&(base>0)&np.isfinite(base)
    db=np.full(p.shape,np.nan);db[support]=10*np.log10(base[support])
    return db,{'method':cfg['version'],'support_fraction':float(support.sum()/max(1,good.sum())),'quality':80,'configuration':cfg,'effective_averages_approx':k,'limitation':'基于局部噪声平稳及Gamma近似；持续宽带信号与噪声可能不可辨识；不是实测噪声标定'}
