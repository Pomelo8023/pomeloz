// ECharts 按需引入：只打包数据对话常用的图表类型、组件与 Canvas 渲染器，
// 避免把地图/3D/树图等冷门系列全部打进 echarts chunk。
import { init, use, registerTheme } from 'echarts/core'
import {
  LineChart,
  BarChart,
  PieChart,
  GaugeChart,
  ScatterChart,
  RadarChart,
  FunnelChart,
  CandlestickChart,
} from 'echarts/charts'
import {
  GridComponent,
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  ToolboxComponent,
  MarkPointComponent,
  MarkLineComponent,
  MarkAreaComponent,
  DatasetComponent,
  VisualMapComponent,
  TransformComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import darkTheme from 'echarts/lib/theme/dark.js'

use([
  LineChart,
  BarChart,
  PieChart,
  GaugeChart,
  ScatterChart,
  RadarChart,
  FunnelChart,
  CandlestickChart,
  GridComponent,
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  ToolboxComponent,
  MarkPointComponent,
  MarkLineComponent,
  MarkAreaComponent,
  DatasetComponent,
  VisualMapComponent,
  TransformComponent,
  CanvasRenderer,
])

registerTheme('dark', darkTheme)

export function initECharts(el: HTMLElement) {
  return init(el, 'dark', { devicePixelRatio: window.devicePixelRatio || 2 })
}
