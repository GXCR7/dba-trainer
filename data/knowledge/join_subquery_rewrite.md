# JOIN 与子查询改写指南

当索引已经建好但查询仍然慢时，问题往往出在 SQL 的写法上。本文整理电商场景中最常用的几类改写手法，并给出改写后的验证方式。

## 一、驱动表与被驱动表的选择

MySQL 的嵌套循环连接会先读驱动表，再对被驱动表的每一行做一次索引查找，因此驱动表的行数决定了被驱动表的查找次数。优化器的选择依据是过滤后行数估算（rows × filtered），一般应让小结果集做驱动表。如果发现优化器选错，可以用 STRAIGHT_JOIN 强制顺序，但更根本的做法是补齐被驱动表的关联索引并更新统计信息（ANALYZE TABLE），让估算重新准确。需要注意 LEFT JOIN 的驱动表由语义固定为左表，不能随意调换，否则会改变结果集语义。

## 二、IN 子查询改写为 JOIN

SELECT * FROM orders WHERE user_id IN (SELECT id FROM users WHERE level = 5) 在旧版本中可能被物化为临时表（DERIVED），也可能退化为 DEPENDENT SUBQUERY 逐行执行。改写为 JOIN：SELECT o.* FROM users u JOIN orders o ON o.user_id = u.id WHERE u.level = 5，可以让优化器按小表驱动、被驱动表走 user_id 索引的方式执行，通常是数量级的提升。改写时要注意去重语义：IN 天然去重，JOIN 可能产生重复行，必要时加 DISTINCT 或确认关联键唯一。

## 三、EXISTS 与 IN 的取舍

EXISTS 判断的是"是否存在"，语义上适合做半连接，遇到匹配即短路返回，在外层结果集小、内层表大时表现更好；IN 适合外层条件值来自一个小集合的场景。相关子查询改写为 EXISTS 后仍然是逐行判断，若内层缺少索引依旧很慢，所以改写的前提永远是为关联列建索引。判断标准很简单：改写后看执行计划里是否还有 DEPENDENT SUBQUERY。

## 四、深分页的延迟关联改写

LIMIT 1000000, 20 的代价在于要读出并丢弃前 100 万行。延迟关联的写法是先只在索引上翻页拿到主键，再回表取整行：SELECT o.* FROM orders o JOIN (SELECT id FROM orders WHERE user_id = 12345 ORDER BY created_at DESC LIMIT 1000000, 20) t ON o.id = t.id。这样子查询走覆盖索引，只在索引上做偏移，回表次数从 100 万降到 20 次。更彻底的做法是游标分页（keyset pagination）：记住上一页最后一条的 created_at 与 id，用 WHERE (created_at, id) < (?, ?) 继续取下一页，代价恒定且不随页码增长。

## 五、批量更新与删除的拆分

一条 UPDATE 影响百万行会长时间持有大量行锁，阻塞线上写入并可能引发主从延迟。规范做法是拆批：按主键区间或时间区间循环，每批 1000 到 5000 行，批间短暂休眠；每批条件必须能走索引，否则每批都是全表扫描。同时应把大事务拆小，避免 undo 膨胀和长事务导致的 purge 延迟。

## 六、用 UNION ALL 拆分 OR 条件

OR 连接不同列时优化器往往无法同时使用两个索引，只能全表扫描。若两侧都能走索引，可以拆成两条查询再用 UNION ALL 合并：SELECT ... WHERE user_id = 12345 UNION ALL SELECT ... WHERE status = 0 AND user_id IS NULL。使用 UNION ALL 而不是 UNION 可以避免额外的去重排序开销，前提是业务确认两个条件集合不重叠或允许重复。

## 七、改写后的验证方式

改写不是终点，必须重新 EXPLAIN 对比：type 是否从 ALL 提升到 ref/range，rows 是否下降，Extra 中的 Using filesort、Using temporary、DEPENDENT SUBQUERY 是否消失；同时用真实数据量压测，比较优化前后的响应时间与扫描行数，并把对比数据记录到工单里。只有计划与实际耗时同时改善，才算真正完成了优化。
