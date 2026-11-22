"""显式高度层与评分空间位置约定。输入任务元数据，输出冻结的ENU高度层和5个空间评分格。

不假定官方竖向间距，不生成实测高度；当前算法为逐层二维IDW，不能冒充全体积三维重建。
依据：规范1.1.1、2.2.1、3.1.2；工程暂定项必须保留依据类别。
"""
import numpy as np
from .configuration import parameters, rules


def finite_number(value) -> bool:
    """JSON任务边界仅接受有限数字，布尔和数字字符串不能冒充米值。"""
    return type(value) in (int, float) and bool(np.isfinite(value))


def validate_vertical_definition(definition: dict) -> None:
    """验证m高度层、WGS84椭球高原点和依据；仅允许显式层表，不默设10m竖向步长。"""
    required = ('origin_height_datum', 'origin_height_evidence', 'region_z_min_m', 'region_height_m',
                'layer_policy', 'layer_heights_m', 'definition_basis', 'definition_evidence')
    if not isinstance(definition, dict) or any(definition.get(key) in (None, '') for key in required):
        raise ValueError('竖向定义缺少原点高度基准/依据、区域范围、显式高度层或任务依据')
    if set(definition) - set(required):
        raise ValueError('竖向定义包含未支持字段')
    if definition['origin_height_datum'] != 'WGS84_ELLIPSOIDAL':
        raise ValueError('ENU原点必须使用明确的WGS84椭球高；正高需先按有依据的N值转换')
    if definition['layer_policy'] != 'explicit_layers':
        raise ValueError('仅支持显式高度层，不推断官方竖向网格间距')
    if definition['definition_basis'] not in ('engineering_declared', 'official'):
        raise ValueError('竖向定义依据须为工程声明或官方资料')
    lower_m, extent_m = definition['region_z_min_m'], definition['region_height_m']
    if not finite_number(lower_m) or not finite_number(extent_m) or extent_m != rules()['field']['scene_vertical_extent_m']:
        raise ValueError('比赛竖向范围应为200m，起始ENU高度须明确')
    layers = definition['layer_heights_m']
    if not isinstance(layers, list) or not layers or len(layers) > parameters()['field']['maximum_height_layers']:
        raise ValueError('显式高度层为空或超过单机配置限额')
    if not all(finite_number(value) for value in layers) or layers != sorted(set(layers)):
        raise ValueError('高度层须为互异、升序的有限米值')
    if any(not lower_m <= height_m <= lower_m + extent_m for height_m in layers):
        raise ValueError('高度层超出声明的200m竖向区域')


def validate_spatial_cells(options: dict, shape: np.ndarray) -> None:
    """评分格必须包含i/j、ENU z、唯一cell_id和取值方式；指定点必须落在该10m格内。"""
    cells = options['evaluation_cells']
    if not isinstance(cells, list) or len(cells) != rules()['field']['scoring_cell_count']:
        raise ValueError('空间评分格必须为5项')
    identifiers, locations = set(), set()
    grid_m = rules()['field']['grid_size_m']
    lower_x, lower_y = options['bounds_m'][:2]
    for cell in cells:
        required = ('cell_id', 'grid_i', 'grid_j', 'z_m', 'value_method')
        if not isinstance(cell, dict) or any(cell.get(name) is None for name in required):
            raise ValueError('每个评分格须明确cell_id、i/j、ENU高度z_m及取值方式')
        if set(cell) - set((*required, 'x_m', 'y_m')):
            raise ValueError('空间评分格包含未支持字段')
        east, north = cell['grid_i'], cell['grid_j']
        if type(east) is not int or type(north) is not int or not 0 <= east < shape[0] or not 0 <= north < shape[1]:
            raise ValueError('空间评分格i/j须为区域内整数')
        if not finite_number(cell['z_m']) or cell['z_m'] not in options['vertical_definition']['layer_heights_m']:
            raise ValueError('评分格高度必须对应显式高度层，不自动借用邻层')
        if cell['value_method'] not in ('cell_center', 'specified_point'):
            raise ValueError('支持格心值或格内明确点值，不假定体积/面积平均')
        if cell['value_method'] == 'specified_point':
            point = [cell.get('x_m'), cell.get('y_m')]
            if not all(finite_number(value) for value in point):
                raise ValueError('指定点评估缺少有限x_m/y_m')
            if not lower_x + east * grid_m <= point[0] < lower_x + (east + 1) * grid_m or not lower_y + north * grid_m <= point[1] < lower_y + (north + 1) * grid_m:
                raise ValueError('指定评估点不在所声明10m网格内')
        elif cell.get('x_m') is not None or cell.get('y_m') is not None:
            raise ValueError('格心模式不接受另填x/y，避免取值位置歧义')
        location = (east, north, cell['z_m'])
        if not isinstance(cell['cell_id'], str) or not cell['cell_id'].strip() or cell['cell_id'] in identifiers or location in locations:
            raise ValueError('评分格标识为空、重复或空间格重复')
        identifiers.add(cell['cell_id'])
        locations.add(location)


def spatial_grid_definition(options: dict, origin: list[float]) -> dict:
    """输出可独立核对的网格及高度契约，来源于冻结任务，不读取参考答案。"""
    keys = ('bounds_m', 'polarization', 'detector', 'bandwidth_hz')
    result = {key: options[key] for key in keys}
    result.update(origin_lon_lat_alt=origin, grid_size_m=rules()['field']['grid_size_m'])
    if options.get('vertical_definition'):
        result.update(vertical_definition=options['vertical_definition'], evaluation_cells=options.get('evaluation_cells', []),
            spatial_contract_version=parameters()['field']['spatial_contract_version'])
    else:
        result.update(height_m=options['height_m'], height_datum=options['height_datum'])
    return result


def cell_query_position(cell: dict, definition: dict) -> list[float]:
    """返回任务预定格心或格内指定点的ENU XYZ米；不是从评分基准反推位置。"""
    if cell['value_method'] == 'specified_point':
        return [cell['x_m'], cell['y_m'], cell['z_m']]
    grid_m = definition['grid_size_m']
    return [definition['bounds_m'][0] + (cell['grid_i'] + .5) * grid_m,
            definition['bounds_m'][1] + (cell['grid_j'] + .5) * grid_m, cell['z_m']]
