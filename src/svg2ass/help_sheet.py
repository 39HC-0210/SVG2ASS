"""Two short, offline reference sheets, loaded only on demand."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QTextBrowser

from .widgets import vbox

STYLE = """<style>p,td,li {line-height:145%;color:#e3e3e3}
        h3 {color:#ffa579;margin:14px 0 6px}b {color:#f5f5f5}code {color:#ffc9a3}</style>"""
USAGE = """
        <h3>01　导入位图</h3>
        <p>将截图拖入窗口或按 Ctrl+V。Ctrl+O 打开新文档，Ctrl+I 把位图放到当前画板。按 Ctrl+N 新建画板，也可以直接点左侧的工具绘图。</p>
        <p>招牌先选「单色提取」或「字幕底板」，按 I 吸取颜色。按 C 框选范围，拖动对比线检查细节。照片可选高、低保真，低清头像可选「动漫插画」，清晰线条可试中心线。</p>
        <h3>02　控制平滑度和复杂度</h3>
        <p>「动漫插画」默认开启「去毛边」65 和「保护尖角」。斜线仍有台阶时，试着调到 80。细线变形时往回调。小图整体轮廓发抖，可将「平滑度」调到 60 左右。精细度控制贴合程度。折线和像素边界不会额外平滑。拐角、忽略面积和锚点上限在「高级设置」中。</p>
        <p>面数按独立对象计算，一个带孔色块为一面，中心线每条占一个名额。锚点不含曲线控制柄。两项填 0 表示不限。过紧的上限会省略小块和孔洞，建议与原图对比。局部描摹只限制新区域。整幅或选区可用 Ctrl+Shift+L 再精简。</p>
        <h3>03　局部修整</h3>
        <p>点「编辑路径」，双击形状进入节点工具。拖动锚点或控制柄，双击线段加点，拖动线段改变弧度，双击锚点切换平滑。按 Alt 分开手柄，Ctrl 对称调整。Shift 框选多个点，方向键微移，Shift ×10，Alt ×0.1。</p>
        <p>按 W 选择推拉工具，按住 Shift 刷过有毛边的一段轮廓，松开鼠标即可局部去毛边。用 [ ] 调节笔刷直径，尽量覆盖三个以上连续锚点。选中对象时只影响选区，Ctrl+Z 撤销。</p>
        <p>重新进入位图描摹，用 C 框出局部。勾选「替换上次描摹的对象」和「仅替换框内」，不会删除手绘或锁定对象。关闭替换可分次提取不同颜色。每次应用都能撤销。</p>
        <h3>04　手绘和代码</h3>
        <p>钢笔单击折线，拖动曲线，点起点闭合。B 工具依次点起点、两个控制点、终点。回车结束，Shift+回车闭合，Ctrl+Z 退回一点，Esc 取消。开放线条会按线宽展开为 ASS 轮廓。</p>
        <p>选中对象时输出选中内容，无选区输出全部可见矢量。底部格式选「纯路径」时请搭配相应的 <code>\\p</code> 精度使用。「绘图标签」可粘贴到字幕文本栏。「分层事件」应粘贴到 Aegisub 事件表。自动模式根据颜色和描边选择纯路径、绘图标签或分层事件。默认自动模式对小幅曲线优先使用带精度的绘图标签。代码区的设置菜单可更改时间、样式、相对坐标和字幕定位。</p>
        <p>没有单独定位时，请让字幕 PlayRes 与画板尺寸一致。单色路径不附带颜色、透明度和样式。底部粘贴指令后按 Ctrl+Enter 应用，Esc 恢复。选区内修改代码会替换原对象。导入 ASS 仅取绘图的形状、位置、主色和透明度，不复现动态特效。</p>
        """
KEYS = """
        <table cellspacing="6">
        <tr><td width="215"><b>V　A　P　B　N</b></td><td>选择、节点、钢笔、贝塞尔、铅笔</td></tr>
        <tr><td><b>R　E　G　S　L　T</b></td><td>矩形、椭圆、多边形、星形、直线、文字转曲</td></tr>
        <tr><td><b>W　D　[　]</b></td><td>推拉、橡皮擦、减小与增大笔刷。推拉时按住 Shift 局部去毛边。选中时仅影响选区，按住 Alt 擦除整个对象。</td></tr>
        <tr><td><b>I　C　H　X</b></td><td>吸管、描摹区域、抓手、交换填充和描边</td></tr>
        <tr><td><b>滚轮 / 空格拖动 / 中键</b></td><td>缩放 / 平移画布</td></tr>
        <tr><td><b>Ctrl+0 / Ctrl+1 / Shift+1</b></td><td>适应画板 / 实际大小 / 适应选区</td></tr>
        <tr><td><b>Shift 单击 / Ctrl 单击</b></td><td>多选 / 轮换重叠对象</td></tr>
        <tr><td><b>Alt 拖动 / Shift 拖动</b></td><td>复制对象 / 约束方向或等比缩放</td></tr>
        <tr><td><b>Ctrl+T / Ctrl+Shift+V</b></td><td>位图描摹 / 粘贴位图</td></tr>
        <tr><td><b>Ctrl+Shift+C / Ctrl+Alt+C</b></td><td>复制 ASS / 复制 SVG</td></tr>
        <tr><td><b>Ctrl+S / Ctrl+E</b></td><td>保存 .s2a 工程 / 导出</td></tr>
        <tr><td><b>Ctrl + Shift + B</b></td><td>批量转换文件，支持多格式同时输出</td></tr>
        <tr><td><b>Alt + 1 / 2 / 3 / 4 / 5</b></td><td>描摹 / 属性 / 图层 / 放大代码区 / 导出</td></tr>
        <tr><td><b>横拖滑块名称</b></td><td>调整数值，双击名称恢复默认值</td></tr>
        <tr><td><b>Alt + 拖数值</b></td><td>横拖调整，Shift 微调，Ctrl 加速</td></tr>
        <tr><td><b>F6 / 按住 Q</b></td><td>原图分屏对比 / 临时查看参考位图</td></tr>
        <tr><td><b>Ctrl + F</b></td><td>专注画布，再按恢复原布局</td></tr>
        <tr><td><b>F3 / F4 / F5 / F11</b></td><td>参考图 / 代码框 / 侧栏 / 全屏</td></tr>
        <tr><td><b>F1 / Shift+F1</b></td><td>使用帮助 / 快捷键</td></tr>
        </table>"""


def reference(parent, keyboard=False):
    dialog = QDialog(parent)
    dialog.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
    dialog.setWindowTitle("快捷键" if keyboard else "使用帮助")
    dialog.resize(595 if keyboard else 610, 560)
    content = QTextBrowser(dialog)
    content.setOpenExternalLinks(False)
    content.document().setDocumentMargin(16)
    content.setHtml(STYLE + (KEYS if keyboard else USAGE))
    vbox(dialog, 0).addWidget(content)
    return dialog
