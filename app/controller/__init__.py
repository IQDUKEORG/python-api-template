"""控制器包：路由壳——DTO 解析 → 调服务入口 → 结果映射，不含业务规则。

新实体：新建 ``<entity>.py`` 提供 ``build_<entity>_controller(repo)`` 工厂，
由 ``main.create_app`` ``include_router`` 装配。``ChainResult`` →
(状态码, 响应体) 的映射纯函数也住在本包对应实体文件里（状态码是传输职责）。
"""
