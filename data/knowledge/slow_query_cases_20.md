# 电商场景慢查询案例集（20 例）

本案例集来自云集商城近一年的慢查询工单复盘，按根因分类整理。每个案例给出典型 SQL、根因与处置方向，用于新人建立"看到症状就能想到根因"的直觉。

## 一、索引失效类（1-8）

案例 1：WHERE DATE(created_at) = '2026-12-01'。在索引列上套函数，索引完全失效，type=ALL，扫描 900 万行。处置：改成 created_at >= '2026-12-01' AND created_at < '2026-12-02' 的区间条件，让范围扫描可用。

案例 2：users.phone 定义为 varchar(20)，SQL 写成 WHERE phone = 13800000000。隐式类型转换使列被转成数字比较，索引失效。处置：业务代码补引号，或统一用字符串参数绑定。

案例 3：订单列表页 SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC LIMIT 1000000, 20。深分页导致前 100 万行全部被扫描并丢弃，越翻越慢。处置：改为延迟关联或基于游标的 keyset 分页（WHERE created_at < 上一页最后时间）。

案例 4：商品搜索 WHERE title LIKE '%手机%'。前导通配符无法利用索引。处置：改为前缀匹配 LIKE '手机%'，或引入搜索引擎/全文索引承担模糊检索。

案例 5：WHERE user_id = 12345 OR status = 0。OR 两侧只有一侧有索引，整体退化为全表扫描。处置：拆成两条查询用 UNION ALL 合并，或为 status 建立可用的联合索引。

案例 6：联合索引 (user_id, status, created_at) 上的查询只用了 status。跳过最左列，索引不可用。处置：调整查询条件或补建 (status, created_at) 索引。

案例 7：JOIN 关联列上没有索引，被驱动表每行都要全表扫描，执行计划出现 Using join buffer。处置：在被驱动表的关联列上建索引，让关联走 eq_ref 或 ref。

案例 8：WHERE order_no = 20261215001，order_no 是 varchar 但传入整数。与案例 2 同类，隐式转换导致索引失效，这类问题在 Java 代码中极易复现。

## 二、排序与临时表类（9-13）

案例 9：WHERE status = 0 ORDER BY created_at DESC。status 上有索引但 created_at 未包含，产生 Using filesort，需要额外排序 30 万行。处置：建立联合索引 (status, created_at)，让排序利用索引顺序。

案例 10：GROUP BY category_id 且无索引，产生 Using temporary + Using filesort。处置：为分组列建立索引，或改写为预聚合统计表。

案例 11：SELECT * FROM products WHERE category_id = 5，返回 120 列中的全部字段，无法覆盖索引。处置：只查业务需要的列，并建立覆盖索引 (category_id, id, title, price)。

案例 12：SELECT DISTINCT user_id FROM orders WHERE status = 1，去重依赖临时表。处置：改为 EXISTS 或增加合适索引让去重走索引有序性。

案例 13：ORDER BY total_amount DESC LIMIT 20 全表排序 800 万行。处置：为排序字段建索引，或改为按预先聚合的榜单表查询。

## 三、写入与锁类（14-17）

案例 14：UPDATE orders SET status = 3 WHERE created_at < '2025-01-01'，一次更新 128 万行，锁表 15 秒，影响线上所有订单写入。处置：分批更新（每次 5000 行 + 主键区间推进），并为 created_at 建立索引缩小扫描范围。

案例 15：DELETE FROM order_items WHERE order_id IN (子查询)。子查询未走索引，删除时产生大面积行锁。处置：先查出主键列表，再按主键分批删除。

案例 16：批量插入 5000 条单条 INSERT，每条都独立事务提交，redo 刷盘次数过多。处置：合并为多值 INSERT 或使用事务批量提交。

案例 17：热点商品库存 UPDATE products SET stock = stock - 1 WHERE id = 10，高并发下同一行锁冲突严重。处置：行内扣减改为队列异步削峰，或使用乐观锁版本号。

## 四、查询形态与架构类（18-20）

案例 18：WHERE status != 3 或 NOT IN 否定条件，优化器放弃索引。处置：改为正向枚举条件 IN (0,1,2)，或改为按状态分区。

案例 19：报表任务一次性 SELECT 全部订单明细，无 LIMIT，单次返回 300 万行，占满网络带宽与内存。处置：分页导出或改为异步离线计算。

案例 20：同一热点查询每秒执行 3000 次，SQL 本身不慢（2ms）但总 QPS 打满 CPU。处置：加缓存（Redis 或本地缓存）并设置合理 TTL，同时做接口层合并请求。
