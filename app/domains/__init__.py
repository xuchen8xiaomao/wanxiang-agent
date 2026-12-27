# -*- coding: utf-8 -*-
"""领域层：按业务域拆分的处理单元。

当前已迁移：④ 停车服务（parking）
待迁移：① 找店导购 / ③ 商场信息（在 pipeline 内以 B/C 分支存在）
"""

from .base import DomainRequest, DomainResult, domain_of

__all__ = ["DomainRequest", "DomainResult", "domain_of"]
