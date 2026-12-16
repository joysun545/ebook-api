"""BF1 settings validation. Structural whites are virtual, never Page/Asset records."""
BUILD = 'BF1-20260919'

def binding(value):
    if not isinstance(value, dict):
        raise ValueError('成书设置无效，请重新确认封面与封底规则')
    if set(value) - {'version', 'blank_front', 'blank_back'}:
        raise ValueError('成书设置包含不支持的字段')
    if type(value.get('version', 1)) is not int or value.get('version', 1) != 1:
        raise ValueError('成书规则版本无效')
    result = {'version': 1}
    for key in ('blank_front', 'blank_back'):
        v = value.get(key, False)
        if type(v) is not bool:
            raise ValueError('是否插入空白封二、封三必须为布尔值')
        result[key] = v
    return result

def validate_publish(settings, pages_count, confirmed):
    # Legacy clients/publications remain readable. BF1 editing opts into explicit confirmation.
    if 'binding' not in settings:
        return
    binding(settings['binding'])
    if pages_count < 2:
        raise ValueError('成书请至少准备封面与封底两张图片；上传数量不要求偶数')
    if confirmed is not True:
        raise ValueError('请先确认成书规则，再发布电子书')
