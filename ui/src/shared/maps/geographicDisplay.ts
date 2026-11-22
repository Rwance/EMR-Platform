/** WGS84/ENU显示配准。只转换显示坐标，不推断接收高度、修改定位或重算场强。 */
export type GeodeticConfiguration = {
    semi_major_axis_m: number;
    inverse_flattening: number;
    geodetic_iteration_limit: number;
    height_tolerance_m: number;
};
export type GeographicPosition = {
    longitude_deg: number;
    latitude_deg: number;
    height_m: number;
};
export type Origin = [
    number,
    number,
    number
];
export const isGeographicOrigin = (origin: unknown): origin is Origin => Array.isArray(origin) && origin.length === 3 && origin.every(Number.isFinite) && Math.abs(origin[0]) <= 180 && Math.abs(origin[1]) < 85;
const radians = (degrees: number) => degrees * Math.PI / 180;
const degrees = (angle: number) => angle * 180 / Math.PI;
/** WGS84参数来自EPSG:4979/4978；顺序严格为lon、lat、椭球高。 */
export function geodeticToEcef(longitude: number, latitude: number, height: number, configuration: GeodeticConfiguration): number[] {
    const flattening = 1 / configuration.inverse_flattening, eccentricitySquared = flattening * (2 - flattening);
    const longitudeRadians = radians(longitude), latitudeRadians = radians(latitude);
    const normal = configuration.semi_major_axis_m / Math.sqrt(1 - eccentricitySquared * Math.sin(latitudeRadians) ** 2);
    return [(normal + height) * Math.cos(latitudeRadians) * Math.cos(longitudeRadians), (normal + height) * Math.cos(latitudeRadians) * Math.sin(longitudeRadians), (normal * (1 - eccentricitySquared) + height) * Math.sin(latitudeRadians)];
}
function ecefToGeodetic(position: number[], configuration: GeodeticConfiguration): GeographicPosition {
    const flattening = 1 / configuration.inverse_flattening, eccentricitySquared = flattening * (2 - flattening);
    const horizontal = Math.hypot(position[0], position[1]);
    let latitude = Math.atan2(position[2], horizontal * (1 - eccentricitySquared)), height = 0;
    for (let iteration = 0; iteration < configuration.geodetic_iteration_limit; iteration++) {
        const normal = configuration.semi_major_axis_m / Math.sqrt(1 - eccentricitySquared * Math.sin(latitude) ** 2);
        height = horizontal / Math.cos(latitude) - normal;
        const next = Math.atan2(position[2], horizontal * (1 - eccentricitySquared * normal / (normal + height)));
        if (Math.abs(next - latitude) < Number.EPSILON * 10) {
            latitude = next;
            break;
        }
        latitude = next;
    }
    const normal = configuration.semi_major_axis_m / Math.sqrt(1 - eccentricitySquared * Math.sin(latitude) ** 2);
    return { longitude_deg: degrees(Math.atan2(position[1], position[0])), latitude_deg: degrees(latitude), height_m: horizontal / Math.cos(latitude) - normal };
}
function rotation(origin: Origin): number[][] {
    const longitude = radians(origin[0]), latitude = radians(origin[1]);
    return [[-Math.sin(longitude), Math.cos(longitude), 0], [-Math.sin(latitude) * Math.cos(longitude), -Math.sin(latitude) * Math.sin(longitude), Math.cos(latitude)], [Math.cos(latitude) * Math.cos(longitude), Math.cos(latitude) * Math.sin(longitude), Math.sin(latitude)]];
}
function inverseEnu(position: number[], origin: Origin, configuration: GeodeticConfiguration): GeographicPosition {
    const base = geodeticToEcef(...origin, configuration), matrix = rotation(origin);
    return ecefToGeodetic(base.map((value, index) => value + matrix.reduce((sum, row, axis) => sum + row[index] * position[axis], 0)), configuration);
}
/** 有明确ENU U时精确逆变换；缺U时反解计算参考面，不把计算面高度回填为实测高度。 */
export function localToGeographic(position: number[], origin: Origin, configuration: GeodeticConfiguration, layerUpM: number | null = null): GeographicPosition {
    if (!isGeographicOrigin(origin) || !position.slice(0, 2).every(Number.isFinite))
        throw Error('缺少有效WGS84计算原点或米制坐标');
    if (layerUpM !== null) {
        if (!Number.isFinite(layerUpM))
            throw Error('ENU高度不是有限数值');
        return inverseEnu([position[0], position[1], layerUpM], origin, configuration);
    }
    let up = 0;
    for (let iteration = 0; iteration < configuration.geodetic_iteration_limit; iteration++) {
        const location = inverseEnu([position[0], position[1], up], origin, configuration);
        const difference = origin[2] - location.height_m;
        if (Math.abs(difference) <= configuration.height_tolerance_m)
            return location;
        up += difference;
    }
    throw Error('参考面逆配准未收敛，停止叠加');
}
/** 地图点击转回原ENU网格；明确U切片沿该U平面求交，未知高度使用原计算参考面。 */
export function geographicToLocal(longitude: number, latitude: number, origin: Origin, configuration: GeodeticConfiguration, layerUpM: number | null = null): number[] {
    if (!isGeographicOrigin(origin) || !Number.isFinite(longitude) || !Number.isFinite(latitude))
        throw Error('地图坐标或原点无效');
    const base = geodeticToEcef(...origin, configuration), matrix = rotation(origin);
    let height = origin[2], position: number[] = [];
    for (let iteration = 0; iteration < configuration.geodetic_iteration_limit; iteration++) {
        const absolute = geodeticToEcef(longitude, latitude, height, configuration);
        position = matrix.map(row => row.reduce((sum, value, index) => sum + value * (absolute[index] - base[index]), 0));
        if (layerUpM === null || Math.abs(layerUpM - position[2]) <= configuration.height_tolerance_m)
            return position;
        height += layerUpM - position[2];
    }
    throw Error('地图点击与高度平面求交未收敛');
}
export type RasterGeometry = {
    x_min_m: number;
    y_min_m: number;
    grid_size_m: number;
    shape: number[];
    layer_z_m?: number | null;
};
/** 纹理网格从西北角开始；原数组仍为grid[j,i]向北递增，不旋转或补齐物理值。 */
export function rasterMesh(geometry: RasterGeometry, origin: Origin, configuration: GeodeticConfiguration, subdivisions: number) {
    const columns = Math.max(1, Math.min(subdivisions, geometry.shape[1])), rows = Math.max(1, Math.min(subdivisions, geometry.shape[0]));
    const width = geometry.shape[1] * geometry.grid_size_m, height = geometry.shape[0] * geometry.grid_size_m;
    const vertices = [];
    for (let row = 0; row <= rows; row++)
        for (let column = 0; column <= columns; column++)
            vertices.push({ u: column / columns, v: row / rows,
                location: localToGeographic([geometry.x_min_m + column / columns * width, geometry.y_min_m + height - row / rows * height], origin, configuration, geometry.layer_z_m ?? null) });
    return { rows, columns, vertices };
}

/** 合格ENU优先；旧记录的空ENU不覆盖有效接收GNSS。原始经纬度的非WGS84基准拒绝直接叠加。 */
export function displayRecordLocation(record:Record<string,any>,origin:Origin,configuration:GeodeticConfiguration,layerUpM:number|null=null){
 const position=[record.position_enu_m,record.position_m].find(candidate=>Array.isArray(candidate)&&candidate.length>=2&&candidate.slice(0,2).every(Number.isFinite));
 if(position){const up=Number.isFinite(position[2])?position[2]:layerUpM;return {...localToGeographic(position,origin,configuration,up),coordinate_basis:up===null?'inverse_computational_reference_surface':'inverse_enu'};}
 if(Number.isFinite(record.longitude_deg)&&Number.isFinite(record.latitude_deg)&&Math.abs(record.longitude_deg)<=180&&Math.abs(record.latitude_deg)<85){
  if(record.geodetic_datum&&record.geodetic_datum!=='WGS84')throw Error('接收坐标基准不是WGS84，未直接叠加');
  return {longitude_deg:record.longitude_deg,latitude_deg:record.latitude_deg,height_m:null,coordinate_basis:'raw_receiver_geographic_coordinates'};
 }
 throw Error('记录缺少有效ENU或接收经纬度，不能放置地图标记');
}
