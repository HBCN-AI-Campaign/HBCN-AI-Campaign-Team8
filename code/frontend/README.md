# React工作台

React/TypeScript、Vite、Ant Design业务前端。当前审核入口是src/views/TaskObjectView.tsx及task-object子模块；其他兼容组件及测试不代表另一个页面路由。

使用Node.js 22与npm，保留package-lock.json，运行npm ci后按[统一启动指南](../启动方法.md)配置HBCN_API_TARGET，再运行npm run dev。正式构建npm run build。VITE_*会进入浏览器，不可写入服务端密钥。

前端可展示不等于服务端完成解析、审核或外部检索。测试保留在tests目录，合成fixture不进入默认业务数据。历史界面原型与专项验收记录不随主包附带。
