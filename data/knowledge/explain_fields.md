# EXPLAIN 执行计划字段解读手册

EXPLAIN 是慢查询诊断的第一手证据。本手册按字段逐个说明如何解读，以及如何用它判断一次优化是否真正生效。

## 一、EXPLAIN 的输出与使用方式

在 SQL 前加 EXPLAIN 即可得到优化器选择的执行计划，每一行代表一次表访问。MySQL 8.0 还支持 EXPLAIN ANALYZE 输出实际耗时，但培训阶段以经典 EXPLAIN 的估算值为准，重点看 type、key、rows、filtered、Extra 五个字段。执行计划是优化器的估算结果，不是实际执行统计，因此 rows 只是参考值，真实扫描行数可能相差数倍；判断优化是否有效时，应结合慢查询日志中的实际耗时与 Handler_read 系列状态变量交叉验证。

## 二、type 字段：访问类型的优先级

type 从好到差依次为 system、const、eq_ref、ref、range、index、ALL。const 表示通过主键或唯一索引定位到唯一一行；eq_ref 表示 JOIN 中被驱动表通过唯一索引定位，是最理想的关联方式；ref 表示通过普通索引的等值匹配定位到多行；range 表示索引上的范围扫描；index 表示扫描整棵索引树（全索引扫描）；ALL 表示全表扫描，是诊断时需要优先处理的红旗。经验上，电商核心链路的查询应至少达到 range，出现 ALL 且 rows 达到十万级时基本可以确定是慢查询的主因。

## 三、possible_keys、key 与 key_len

possible_keys 是优化器认为可能可用的索引，key 是最终真正选用的索引，两者不一致时通常说明有更优索引未被选中，需要检查统计信息是否陈旧或索引顺序是否不合理。key 为 NULL 表示没有使用任何索引，需要结合 WHERE 条件逐列比对最左前缀。key_len 表示实际使用的索引字节数，可以反推出用到了联合索引的哪几列：varchar(64) 的 utf8mb4 列在可空情况下占 259 字节，int 占 4 字节，据此可以判断"联合索引只用到第一列"这类问题。

## 四、rows 与 filtered：扫描量的估算

rows 是优化器估算需要扫描的行数，多表 JOIN 时每一行的数字是相对上一张表的累计估算，判断总扫描量要把各行的 rows 相乘。filtered 表示扫描到的行中满足剩余条件的百分比，rows × filtered 才更接近实际参与后续关联的行数。当 filtered 很低（例如 10% 以下）而 rows 很大时，说明索引的选择性不足，大量记录是被过滤掉的无效扫描，这通常意味着需要调整索引列顺序或者补充更精确的索引。

## 五、Extra 中的关键信号

Extra 是信息量最大的字段。Using index 表示覆盖索引，无需回表，是最优信号；Using index condition 表示使用了索引下推，减少了回表次数；Using where 表示在存储引擎返回行之后还要在 Server 层过滤，常与索引列未被完全使用同时出现；Using filesort 表示无法利用索引顺序完成排序，需要在内存或磁盘上额外排序，是 ORDER BY 类慢查询的直接证据；Using temporary 表示使用了内部临时表，常见于 GROUP BY 与 DISTINCT 无合适索引、UNION 去重等场景；Using join buffer 表示被驱动表没有可用索引，只能做块嵌套循环连接。

## 六、select_type 与子查询的执行形态

select_type 标识查询块的类型。SIMPLE 表示没有子查询或关联；PRIMARY 是外层查询；SUBQUERY 是 SELECT 列表或 WHERE 中的不相关子查询，通常会被物化一次；DEPENDENT SUBQUERY 是相关子查询，外层每行都要执行一次，是最常见的性能杀手；DERIVED 表示 FROM 子句中的派生表（物化临时表）。诊断中出现 DEPENDENT SUBQUERY 时，应优先考虑改写为 JOIN 或 EXISTS，把"逐行执行"变成"一次集合连接"。

## 七、如何用执行计划判断优化是否生效

一次合格的优化前后对比应至少满足三点：type 由 ALL 提升到 range 或 ref；rows 显著下降（通常下降一个数量级以上）；Extra 中的 Using filesort 或 Using temporary 消失。如果只修改了 SQL 写法而没有重新查看执行计划，很容易出现"看起来优化了但优化器仍然不走索引"的假优化。规范做法是：先把优化前的执行计划记录下来，改动后再次 EXPLAIN，对比三项指标，并把对比结果写入工单。
