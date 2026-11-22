/** Leaflet上的场图纹理配准；透明掩膜与原色值沿用已有场图，不执行场强重建。 */
import * as L from 'leaflet';
import type { rasterMesh } from './geographicDisplay';
type Mesh = ReturnType<typeof rasterMesh>;
/** 通过小网格三角纹理变换表达ENU到WebMercator的非线性映射，避免仅按经纬度外包框拉伸。 */
export class GeographicRaster extends L.Layer {
    private canvas: HTMLCanvasElement;
    private mapInstance: L.Map | null = null;
    constructor(private image: HTMLCanvasElement, private mesh: Mesh, private opacity: number, private seamOverlapPx:number) {
        super();
        this.canvas = document.createElement('canvas');
        this.canvas.className = 'georeferenced-field-raster leaflet-zoom-hide';
        this.canvas.style.pointerEvents = 'none';
    }
    onAdd(map: L.Map): this { this.mapInstance = map; map.getPane('overlayPane')!.appendChild(this.canvas); map.on('moveend zoomend resize', this.draw, this); this.draw(); return this; }
    onRemove(map: L.Map): this { map.off('moveend zoomend resize', this.draw, this); this.canvas.remove(); this.mapInstance = null; return this; }
    update(image: HTMLCanvasElement, mesh: Mesh) { this.image = image; this.mesh = mesh; this.draw(); }
    setOpacity(opacity: number) { this.opacity = opacity; this.canvas.style.opacity = String(opacity); }
    private draw = () => {
        const map = this.mapInstance;
        if (!map)
            return;
        const size = map.getSize(), ratio = window.devicePixelRatio || 1;
        this.canvas.width = Math.round(size.x * ratio);
        this.canvas.height = Math.round(size.y * ratio);
        this.canvas.style.width = size.x + 'px';
        this.canvas.style.height = size.y + 'px';
        this.canvas.style.opacity = String(this.opacity);
        L.DomUtil.setPosition(this.canvas, map.containerPointToLayerPoint([0, 0]));
        const context = this.canvas.getContext('2d')!;
        context.setTransform(ratio, 0, 0, ratio, 0, 0);
        const vertices = this.mesh.vertices.map(vertex => ({ source: [vertex.u * this.image.width, vertex.v * this.image.height], screen: map.latLngToContainerPoint([vertex.location.latitude_deg, vertex.location.longitude_deg]) }));
        const stride = this.mesh.columns + 1;
        for (let row = 0; row < this.mesh.rows; row++)
            for (let column = 0; column < this.mesh.columns; column++) {
                const northwest = row * stride + column, northeast = northwest + 1, southwest = northwest + stride, southeast = southwest + 1;
                this.drawTriangle(context, [vertices[northwest], vertices[northeast], vertices[southeast]]);
                this.drawTriangle(context, [vertices[northwest], vertices[southeast], vertices[southwest]]);
            }
    };
    private drawTriangle(context: CanvasRenderingContext2D, vertices: {
        source: number[];
        screen: L.Point;
    }[]) {
        const [first, second, third] = vertices;
        const [sourceX0, sourceY0] = first.source, [sourceX1, sourceY1] = second.source, [sourceX2, sourceY2] = third.source;
        const denominator = sourceX0 * (sourceY1 - sourceY2) + sourceX1 * (sourceY2 - sourceY0) + sourceX2 * (sourceY0 - sourceY1);
        if (denominator === 0)
            return;
        const coefficients = (values: number[]) => [
            (values[0] * (sourceY1 - sourceY2) + values[1] * (sourceY2 - sourceY0) + values[2] * (sourceY0 - sourceY1)) / denominator,
            (values[0] * (sourceX2 - sourceX1) + values[1] * (sourceX0 - sourceX2) + values[2] * (sourceX1 - sourceX0)) / denominator,
            (values[0] * (sourceX1 * sourceY2 - sourceX2 * sourceY1) + values[1] * (sourceX2 * sourceY0 - sourceX0 * sourceY2) + values[2] * (sourceX0 * sourceY1 - sourceX1 * sourceY0)) / denominator
        ];
        const horizontal = coefficients(vertices.map(vertex => vertex.screen.x)), vertical = coefficients(vertices.map(vertex => vertex.screen.y));
        const center={x:vertices.reduce((sum,vertex)=>sum+vertex.screen.x,0)/3,y:vertices.reduce((sum,vertex)=>sum+vertex.screen.y,0)/3};
        const clipping=vertices.map(vertex=>{const east=vertex.screen.x-center.x,north=vertex.screen.y-center.y;const distance=Math.hypot(east,north);return {x:vertex.screen.x+east/distance*this.seamOverlapPx,y:vertex.screen.y+north/distance*this.seamOverlapPx};});
        // 仅扩大屏幕裁剪边界消除抗锯齿接缝；原RGBA和透明缺测掩膜不改写。
        context.save();
        context.beginPath();
        context.moveTo(clipping[0].x,clipping[0].y);
        context.lineTo(clipping[1].x,clipping[1].y);
        context.lineTo(clipping[2].x,clipping[2].y);
        context.closePath();
        context.clip();
        context.transform(horizontal[0], vertical[0], horizontal[1], vertical[1], horizontal[2], vertical[2]);
        context.drawImage(this.image, 0, 0);
        context.restore();
    }
}
