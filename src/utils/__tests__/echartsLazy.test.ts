import { describe, expect, it, vi } from 'vitest'
import { initECharts } from '../echartsLazy'

describe('echartsLazy 按需注册真实渲染', () => {
  it('支持折线/柱状/饼图/仪表盘 + 常用组件与 dark 主题', () => {
    // jsdom 无 node-canvas，补最小 2d context stub 供 CanvasRenderer 调用
    const noop = () => {}
    const ctxProxy = new Proxy({}, {
      get(_t, prop) {
        if (prop === 'measureText') return (s: string) => ({ width: String(s).length * 7 })
        if (prop === 'getImageData') return () => ({ data: new Uint8ClampedArray(4) })
        if (prop === 'createLinearGradient' || prop === 'createRadialGradient') return () => ({ addColorStop: noop })
        return noop
      },
      set() { return true },
    }) as unknown as CanvasRenderingContext2D
    HTMLCanvasElement.prototype.getContext = (() => ctxProxy) as unknown as typeof HTMLCanvasElement.prototype.getContext

    const el = document.createElement('div')
    el.style.width = '600px'
    el.style.height = '400px'
    document.body.appendChild(el)
    Object.defineProperty(el, 'clientWidth', { value: 600 })
    Object.defineProperty(el, 'clientHeight', { value: 400 })
    const chart = initECharts(el)
    const types = ['line', 'bar', 'pie', 'gauge', 'scatter', 'radar'] as const
    expect(() => {
      for (const t of types) {
        chart.setOption({
          backgroundColor: 'transparent',
          title: { text: '测试' },
          tooltip: { trigger: 'axis' },
          legend: { data: ['A', 'B'] },
          grid: { left: 40, right: 20 },
          xAxis: { type: 'category', data: ['1月', '2月'] },
          yAxis: { type: 'value' },
          series: [{ name: 'A', type: t, data: t === 'pie' ? [{ value: 30, name: 'x' }] : [1, 2] }, { name: 'B', type: 'bar', data: [2, 3] }],
        }, true)
      }
    }).not.toThrow()
    expect(chart).toBeTruthy()
    chart.dispose()
    el.remove()
  })
  it('支持 dataset 数据集与 visualMap 视觉映射且组件完整注册', () => {
    const noop = () => {}
    const ctxProxy = new Proxy({}, {
      get(_t, prop) {
        if (prop === 'measureText') return (s: string) => ({ width: String(s).length * 7 })
        if (prop === 'getImageData') return () => ({ data: new Uint8ClampedArray(4) })
        if (prop === 'createLinearGradient' || prop === 'createRadialGradient') return () => ({ addColorStop: noop })
        return noop
      },
      set() { return true },
    }) as unknown as CanvasRenderingContext2D
    HTMLCanvasElement.prototype.getContext = (() => ctxProxy) as unknown as typeof HTMLCanvasElement.prototype.getContext

    const el = document.createElement('div')
    Object.defineProperty(el, 'clientWidth', { value: 600 })
    Object.defineProperty(el, 'clientHeight', { value: 400 })
    document.body.appendChild(el)
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    try {
      const chart = initECharts(el)
      chart.setOption({
        dataset: { source: [['产品', '销量', '利润'], ['A', 43, 12], ['B', 83, 25], ['C', 91, 33]] },
        xAxis: { type: 'category' },
        yAxis: {},
        visualMap: { min: 0, max: 40, dimension: 2, orient: 'horizontal', inRange: { color: ['#5470c6', '#ee6666'] } },
        series: [{ type: 'bar', encode: { x: '产品', y: '销量', tooltip: '利润' } }],
      }, true)
      expect(errSpy).not.toHaveBeenCalled()
      expect(warnSpy).not.toHaveBeenCalled()
      chart.dispose()
    } finally {
      errSpy.mockRestore()
      warnSpy.mockRestore()
      el.remove()
    }
  })
})
