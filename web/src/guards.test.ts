import { describe, expect, it } from 'vitest'
import { cidFromParam, isImeConfirmingEnter } from './guards'

describe('isImeConfirmingEnter', () => {
  it('普通回车（已结束组字）不拦截', () => {
    expect(isImeConfirmingEnter({ isComposing: false, keyCode: 13 })).toBe(false)
  })

  it('组字进行中的回车（isComposing=true）拦截', () => {
    expect(isImeConfirmingEnter({ isComposing: true, keyCode: 13 })).toBe(true)
    expect(isImeConfirmingEnter({ isComposing: true, keyCode: 229 })).toBe(true)
  })

  it('Safari 乱序确认回车（keyCode=229 但 isComposing 已复位）拦截', () => {
    expect(isImeConfirmingEnter({ isComposing: false, keyCode: 229 })).toBe(true)
  })

  it('缺 isComposing 字段的旧事件对象按 keyCode 判断', () => {
    expect(isImeConfirmingEnter({ keyCode: 13 })).toBe(false)
    expect(isImeConfirmingEnter({ keyCode: 229 })).toBe(true)
  })
})

describe('cidFromParam', () => {
  it('纯数字字符串解析为 number', () => {
    expect(cidFromParam('3')).toBe(3)
    expect(cidFromParam('0')).toBe(0)
  })

  it('NaN 路径返回 null（不发起 /conversations/NaN 请求）', () => {
    expect(cidFromParam('abc')).toBeNull()
    expect(cidFromParam('12abc')).toBeNull()
    expect(cidFromParam('NaN')).toBeNull()
  })

  it('undefined 与空串返回 null（未选会话）', () => {
    expect(cidFromParam(undefined)).toBeNull()
    expect(cidFromParam('')).toBeNull()
  })
})
