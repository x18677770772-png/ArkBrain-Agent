"""脱敏闸门（裁决1：脱敏在 Adapter 前；裁决8：患者可识别信息禁出域）。

三模式（正则，出域前执行，最迟上游调用前）：
  1. 手机号：1[3-9] 共 11 位 → [PHONE_n_<随机后缀>]
  2. 身份证号：18 位 + GB11643 校验位算法（校验不过不拦，避免误杀订单号等）→ [ID_n_<随机后缀>]
  3. 姓+称谓：单姓 + 先生/女士/小姐（姓氏白名单收窄，"欧阳女士/老先生"等不拦）→ [NAME_n_<随机后缀>]
同值同占位符（跨消息段全局一致）；响应侧还原受三重安全约束（见 restore，D-012）。
开关：ARK_GATEWAY_DESENS=on/off（默认 on）；响应还原 ARK_GATEWAY_RESTORE=on/off（默认 off，
——上游可编造占位符触发 PII 注入，默认关闭是安全权衡，详见 restore 与 D-012）。
"""
import re
import secrets
from dataclasses import dataclass, field

# ---------------------------------------------------------------- 三模式正则

PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")

# 18 位候选（末位 X/x 可），命中后再过校验位
ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")

# 常见单姓白名单（百家姓高频单姓；复姓如"欧阳"刻意不拦——只拦单姓形态）
_SURNAME_CHARS = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
    "戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳鲍史唐"
    "费廉岑薛雷贺倪汤滕殷罗毕安常乐于时傅皮卞齐康伍余元卜顾孟平黄和"
    "穆萧尹姚邵汪祁毛禹狄米贝明计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮"
    "蓝闵席季麻强贾路娄危江童颜郭梅盛刁钟徐邱骆高夏蔡田樊胡凌霍虞万"
    "支柯管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚程邢"
    "滑裴陆荣翁荀羊甄曲家封储羿汲邴糜松井段富巫乌焦巴弓牧隗山谷车侯"
    "全班仰秋仲伊宫宁仇甘厉戎祖武符刘景詹束龙叶司韶郜黎薄印宿白怀蒲"
    "从鄂索咸籍赖卓蔺屠蒙池乔阴胥能苍双闻翟谭贡劳姬申冉宰郦雍桑桂濮"
    "牛寿通边扈燕冀郏浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎"
    "戈廖庾终居衡步都耿满弘匡国文寇广禄阙东欧殳沃利蔚越夔隆师巩聂晁"
    "勾敖融冷辛阚那简饶空曾沙养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓"
    "丁王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹"
    "彭曾肖田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石"
    "廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱"
    "严覃武戴莫孔向汤"
)
_NAME_RE = re.compile(f"(?P<body>[{_SURNAME_CHARS}](?:先生|女士|小姐))")

# 身份证校验位（GB 11643-1999）
_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK_CODES = "10X98765432"


def id_checksum_ok(value: str) -> bool:
    """18 位身份证校验位算法：前 17 位加权和 mod 11 查表比对末位。"""
    if len(value) != 18:
        return False
    total = sum(int(ch) * w for ch, w in zip(value[:17], _ID_WEIGHTS))
    return value[-1].upper() == _ID_CHECK_CODES[total % 11]


# ---------------------------------------------------------------- 脱敏器

@dataclass
class Desensitizer:
    """一次请求一个实例：跨消息段共享占位符序号（同值同占位符）。"""
    counters: dict[str, int] = field(default_factory=lambda: {"phone": 0, "id": 0, "name": 0})
    mapping: dict[str, str] = field(default_factory=dict)      # 占位符 → 原文（响应还原用）
    req_ph_counts: dict[str, int] = field(default_factory=dict)  # 占位符在请求侧出现次数（还原上限依据）
    _value_to_ph: dict[str, str] = field(default_factory=dict)

    # 128-bit 随机数映射为纯字母，避免后缀再命中手机号／身份证正则。
    _nonce: str = field(default_factory=lambda: secrets.token_hex(16).translate(
        str.maketrans("0123456789", "ghijklmnop")), init=False, repr=False)

    def _placeholder(self, kind: str, value: str) -> str:
        if value in self._value_to_ph:
            placeholder = self._value_to_ph[value]
            self.req_ph_counts[placeholder] += 1
            return placeholder
        self.counters[kind] += 1
        placeholder = f"[{kind.upper()}_{self.counters[kind]}_{self._nonce}]"
        self._value_to_ph[value] = placeholder
        self.mapping[placeholder] = value
        self.req_ph_counts[placeholder] = 1
        return placeholder

    def clean(self, text: str) -> str:
        """对单段文本执行三模式脱敏。"""
        text = PHONE_RE.sub(lambda m: self._placeholder("phone", m.group(0)), text)

        def _id_sub(m: re.Match) -> str:
            if not id_checksum_ok(m.group(0)):
                return m.group(0)
            return self._placeholder("id", m.group(0))

        text = ID_RE.sub(_id_sub, text)
        text = _NAME_RE.sub(lambda m: self._placeholder("name", m.group("body")), text)

        return text

    def restore(self, text: str) -> str:
        """仅还原本请求生成的映射；超请求次数整体保留，否则最多一次。

        单遍扫描原始响应，避免把替换插入的原文再次解释为占位符。
        字面量和 HTML 实体不解码；默认仍由 app.py 关闭还原（D-012）。
        """
        allowed = {ph for ph in self.mapping
                   if 0 < text.count(ph) <= self.req_ph_counts.get(ph, 0)}
        if not allowed:
            return text
        pattern = re.compile("|".join(re.escape(ph) for ph in allowed))
        restored = set()

        def replace(match: re.Match) -> str:
            ph = match.group(0)
            if ph in restored:
                return ph
            restored.add(ph)
            return self.mapping[ph]

        return pattern.sub(replace, text)

    @property
    def hits(self) -> dict[str, int]:
        result = dict(self.counters)
        result["total"] = sum(self.counters.values())
        return result


def desensitize(text: str) -> dict[str, str]:
    """便捷单段入口：返回 {cleaned_text}（测试/一次性场景用）。"""
    return Desensitizer().clean(text)
