# pairwise-deeplink-backstack

## 领域

应用开发

## 主题

深链跳转与回退栈

## 说明

返回按来源栈、入口按场景、登录按回跳。

## 目录

- `mobile/__init__.py`
- `mobile/deeplink.py`：15 个待实现函数，当前全部抛出 `NotImplementedError`
- `tests/test_deeplink.py`：15 个参数化用例
- `conftest.py`：把仓库根目录加入 `sys.path`

## 运行

```bash
python -m pytest -q
```

初始状态：15 个用例全部失败。
