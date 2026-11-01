-- =============================================================================
-- 版本 2026-11-01　智能审核按「规则序号」合并展示
-- 目标库：PostgreSQL  hbcn_business_develop.check_results
-- 影响表：check_results（唯一改动表）
-- 变更内容：
--   1) 新增 rule_no   规则序号（明细规则表 1~33），0 表示未归入序号
--   2) 新增 sub_no    明细序号（同一规则序号下的子规则序号）
--   3) status 枚举新增 SKIP（规则不适用）；本版起「不适用」也落库，
--      旧版在 persist 阶段直接丢弃 skip 记录
-- 说明：app.execution.migrate 走 Base.metadata.create_all，对**已存在**的表
--       不会补列。已上线过的库必须执行本脚本的 ALTER 部分。
--       全新库直接跑 migrate 即可，无需本脚本。
-- =============================================================================


-- =============================================================================
-- 一、PostgreSQL（生产 / 开发）
--    业务 schema 固定为 hbcn_business_develop。
--    下面所有语句都带 schema 前缀，因此不依赖 search_path；
--    仍建议先执行 0.1 的 SET，方便人工排查时直接写裸表名。
-- =============================================================================

-- 0.1 schema 就位（部署方首次执行；已存在则跳过。无 CREATE 权限时由 DBA 执行）
--     注意：不要和后面的业务 DDL 包在同一个事务里，CREATE SCHEMA 应先行提交。
CREATE SCHEMA IF NOT EXISTS hbcn_business_develop;

-- 0.2 会话内默认 schema（仅影响本连接，不影响其他客户端）
SET search_path TO hbcn_business_develop;

-- 1.1 新增两列（幂等）
ALTER TABLE hbcn_business_develop.check_results
    ADD COLUMN IF NOT EXISTS rule_no INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS sub_no  INTEGER NOT NULL DEFAULT 0;

COMMENT ON COLUMN hbcn_business_develop.check_results.rule_no IS '规则序号（明细规则表 1~33），0=未归入序号';
COMMENT ON COLUMN hbcn_business_develop.check_results.sub_no  IS '明细序号（同一规则序号下的子规则序号）';

-- 1.2 枚举增加 SKIP
--     模型里 Enum(CheckStatus) 取成员名，故新增值为大写 'SKIP'。
--     先确认现有取值大小写，再执行对应语句（见文末校验 3.1）。
--     若报 type "hbcn_business_develop.checkstatus" does not exist，
--     说明该库 status 是 varchar 而非枚举，跳过本节即可。
--     ALTER TYPE ... ADD VALUE 需单独提交，不要和后续语句包在同一个事务里。
ALTER TYPE hbcn_business_develop.checkstatus ADD VALUE IF NOT EXISTS 'SKIP';
-- 若线上枚举是小写取值，改用：ALTER TYPE hbcn_business_develop.checkstatus ADD VALUE IF NOT EXISTS 'skip';

-- 1.3 历史数据回填（新规则 id 形如 R11S03，可直接解析）
UPDATE hbcn_business_develop.check_results
SET rule_no = (regexp_match(rule_id, '^R([0-9]{2})S([0-9]{2})$'))[1]::int,
    sub_no  = (regexp_match(rule_id, '^R([0-9]{2})S([0-9]{2})$'))[2]::int
WHERE rule_id ~ '^R[0-9]{2}S[0-9]{2}$'
  AND rule_no = 0;


-- =============================================================================
-- 二、SQLite（单机演示 / 验收）
--     status 为 VARCHAR(4)，无枚举类型，'skip' 长度正好 4，无需改类型。
--     SQLite 无 schema 概念，表名不带前缀，与本脚本第一节互不影响。
-- =============================================================================

-- 2.1 新增两列
--     SQLite 不支持 ADD COLUMN IF NOT EXISTS，重复执行会报 duplicate column name，
--     忽略该报错即可；也可先查 PRAGMA table_info(check_results) 判断。
ALTER TABLE check_results ADD COLUMN rule_no INTEGER NOT NULL DEFAULT 0;
ALTER TABLE check_results ADD COLUMN sub_no  INTEGER NOT NULL DEFAULT 0;

-- 2.2 历史数据回填
UPDATE check_results
SET rule_no = CAST(substr(rule_id, 2, 2) AS INTEGER),
    sub_no  = CAST(substr(rule_id, 5, 2) AS INTEGER)
WHERE rule_id GLOB 'R[0-9][0-9]S[0-9][0-9]'
  AND rule_no = 0;


-- =============================================================================
-- 三、执行后校验
-- =============================================================================

-- 3.1 枚举现有取值（PG）——确认 SKIP 是否已生效、大小写是否与写入值一致
-- SELECT enumlabel FROM pg_enum
--  WHERE enumtypid = 'hbcn_business_develop.checkstatus'::regtype
--  ORDER BY enumsortorder;

-- 3.2 列是否就位（PG）
-- SELECT table_schema, column_name, data_type, is_nullable, column_default
--   FROM information_schema.columns
--  WHERE table_schema = 'hbcn_business_develop'
--    AND table_name = 'check_results'
--    AND column_name IN ('rule_no', 'sub_no');

-- 3.3 回填覆盖率——rule_no = 0 的应当只剩「原件识别待核实」这类技术检查
-- SELECT rule_id, count(*) FROM hbcn_business_develop.check_results
--  WHERE rule_no = 0 GROUP BY rule_id;

-- 3.4 每个任务的规则序号行数（应为 33，加 1 条技术提示共 34 行）
-- SELECT task_id, count(DISTINCT rule_no) FILTER (WHERE rule_no > 0) AS rule_no_count
--   FROM hbcn_business_develop.check_results GROUP BY task_id ORDER BY task_id;


-- =============================================================================
-- 四、回滚
-- =============================================================================
-- PG  : ALTER TABLE hbcn_business_develop.check_results
--        DROP COLUMN IF EXISTS sub_no, DROP COLUMN IF EXISTS rule_no;
--       ALTER TYPE hbcn_business_develop.checkstatus RENAME TO checkstatus_old;
--       （枚举值不支持直接 DROP，回滚枚举需重建类型，通常保留多出的 SKIP 值即可，
--         不影响旧代码）
-- SQLite: 不支持 DROP COLUMN，需重建表；演示库直接删库重跑 seed 更简单。
--         注意：本版起 skip 记录会落库，回退到旧版后端时这些行会出现在结果里，
--         旧前端不识别 skip 状态，需同时回退数据（重跑旧版规则引擎）。
-- =============================================================================
