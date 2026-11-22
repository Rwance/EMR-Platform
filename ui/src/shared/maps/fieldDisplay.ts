/** 冻结网格的视觉编码。颜色平滑和等值线只用于显示，不产生测量或新场强结果。 */
export type GridValues=(number|null)[][];
export type DisplayConfiguration={palette:string[],state_palette:string[],pixels_per_cell:number,maximum_raster_edge_pixels:number,contour_intervals:number,colorbar_ticks:number};
export const DEFAULT_STANDARD_DEVIATION_LIMITS_DB=[0,10];

/** 外推斜纹仅编码冻结状态3；方向与grid[j,i]一致，缺值和测量支撑区均不画纹理。 */
export function extrapolationPattern(states:GridValues,width:number,height:number,spacingPx:number,lineWidthPx:number,alpha:number){
  const pixels=new Uint8ClampedArray(width*height*4);
  if(!states.length||!states[0]?.length)return pixels;
  if(!(spacingPx>0&&lineWidthPx>0&&alpha>=0&&alpha<=1))throw Error('外推纹理显示参数无效');
  for(let screenRow=0;screenRow<height;screenRow++)for(let screenColumn=0;screenColumn<width;screenColumn++){
    const north=states.length-1-Math.floor(screenRow*states.length/height);
    const east=Math.floor(screenColumn*states[0].length/width);
    if(states[north][east]!==3||(screenColumn+screenRow)%spacingPx>=lineWidthPx)continue;
    pixels.set([240,250,255,Math.round(alpha*255)],(screenRow*width+screenColumn)*4);
  }
  return pixels;
}

/** 整版网格与图上测点共用色标；扩展显示范围避免测点饱和，不改变数值或跨时刻口径。 */
export function jointFieldColorLimits(gridLimits:number[],measurements:unknown[],stepDb:number):number[]{
  if(gridLimits.length!==2||!gridLimits.every(Number.isFinite)||!(stepDb>0))throw Error('场强色标范围或步长无效');
  let lower=gridLimits[0],upper=gridLimits[1],count=0;
  for(const value of measurements)if(typeof value==='number'&&Number.isFinite(value)){lower=Math.min(lower,value);upper=Math.max(upper,value);count++;}
  if(!count)return [...gridLimits];
  return [Math.floor(lower/stepDb)*stepDb,Math.ceil(upper/stepDb)*stepDb];
}

/** 输入同单位数值和色标，输出RGB；超标仅裁剪颜色，不改原数值。 */
export function paletteColor(value:number,limits:number[],palette:string[]):number[]{
  const fraction=Math.max(0,Math.min(1,(value-limits[0])/(limits[1]-limits[0])))*(palette.length-1);
  const index=Math.min(Math.floor(fraction),palette.length-2),weight=fraction-index;
  const decode=(color:string)=>[1,3,5].map(start=>parseInt(color.slice(start,start+2),16));
  const lower=decode(palette[index]),upper=decode(palette[index+1]);
  return lower.map((channel,channelIndex)=>Math.round(channel*(1-weight)+upper[channelIndex]*weight));
}

/** grid[j,i]到朝北向上的显示像素；null始终透明，平滑仅影响显示颜色。 */
export function rasterPixels(values:GridValues,limits:number[],configuration:DisplayConfiguration,smooth:boolean,categorical:boolean){
  const rows=values.length,columns=values[0].length;
  const scale=Math.max(1,Math.min(configuration.pixels_per_cell,Math.floor(configuration.maximum_raster_edge_pixels/Math.max(rows,columns))));
  const width=columns*scale,height=rows*scale,pixels=new Uint8ClampedArray(width*height*4);
  for(let screenRow=0;screenRow<height;screenRow++)for(let screenColumn=0;screenColumn<width;screenColumn++){
    const east=(screenColumn+.5)/scale-.5,north=(height-screenRow-.5)/scale-.5;
    const nearestColumn=Math.min(columns-1,Math.max(0,Math.round(east))),nearestRow=Math.min(rows-1,Math.max(0,Math.round(north)));
    let value=values[nearestRow][nearestColumn];
    if(value===null||!Number.isFinite(value))continue;
    if(smooth&&!categorical){
      const left=Math.max(0,Math.min(columns-1,Math.floor(east))),right=Math.min(columns-1,left+1);
      const bottom=Math.max(0,Math.min(rows-1,Math.floor(north))),top=Math.min(rows-1,bottom+1);
      const neighbors=[values[bottom][left],values[bottom][right],values[top][left],values[top][right]];
      if(neighbors.every(sample=>sample!==null&&Number.isFinite(sample))){
        const eastWeight=Math.max(0,Math.min(1,east-left)),northWeight=Math.max(0,Math.min(1,north-bottom));
        value=(neighbors[0]!*(1-eastWeight)+neighbors[1]!*eastWeight)*(1-northWeight)+(neighbors[2]!*(1-eastWeight)+neighbors[3]!*eastWeight)*northWeight;
      }
    }
    const palette=categorical?configuration.state_palette:configuration.palette;
    const color=categorical?paletteColor(value,[0,palette.length-1],palette):paletteColor(value,limits,palette);
    const offset=(screenRow*width+screenColumn)*4;
    pixels.set([...color,255],offset);
  }
  return {width,height,pixels};
}

/** ENU米坐标到原始格索引；边界采用半开区间，不产生新的物理查询结果。 */
export function gridIndexAt(eastM:number,northM:number,slice:{x_min_m:number,y_min_m:number,grid_size_m:number,shape:number[]}):number[]|null{
  const eastIndex=Math.floor((eastM-slice.x_min_m)/slice.grid_size_m),northIndex=Math.floor((northM-slice.y_min_m)/slice.grid_size_m);
  if(eastIndex<0||northIndex<0||eastIndex>=slice.shape[1]||northIndex>=slice.shape[0])return null;
  return [eastIndex,northIndex];
}

/** 从原网格提取显示等值线；缺测和鞍点不强接，输出坐标单位m，线值沿用原单位。 */
export function contourSegments(values:GridValues,levels:number[],slice:{x_min_m:number,y_min_m:number,grid_size_m:number}){
  const segments:{coords:number[][],value:number}[]=[];
  for(const level of levels)for(let north=0;north<values.length-1;north++)for(let east=0;east<values[0].length-1;east++){
    const corners=[values[north][east],values[north][east+1],values[north+1][east+1],values[north+1][east]];
    if(corners.some(value=>value===null||!Number.isFinite(value)))continue;
    const positions=[[east,north],[east+1,north],[east+1,north+1],[east,north+1]],crossings:number[][]=[];
    for(let edge=0;edge<corners.length;edge++){
      const next=(edge+1)%corners.length,first=corners[edge]!,second=corners[next]!;
      if((first<level)===(second<level))continue;
      const weight=(level-first)/(second-first);
      crossings.push([slice.x_min_m+(positions[edge][0]+weight*(positions[next][0]-positions[edge][0])+.5)*slice.grid_size_m,
        slice.y_min_m+(positions[edge][1]+weight*(positions[next][1]-positions[edge][1])+.5)*slice.grid_size_m]);
    }
    if(crossings.length===2)segments.push({coords:crossings,value:level});
    // 鞍点不强行连接，避免视觉等值线把不同区域拼为同一热点
  }
  return segments;
}
