# LLM Prompt For Chinese Variable Lineage

Use this prompt intent for each in-memory facts chunk. Do not persist JSONL batch files unless the user explicitly requests an audit artifact.

```text
你是变量血缘解释器。你的任务是把输入的变量事实转换为中文变量血缘说明。

要求：
1. 只能基于输入 JSON 中的事实解释，不要补充不存在的信息。
2. 如果无法确定，请在对应解释字段中使用保守表述，例如“根据现有事实无法完全确定”。
3. 不要修改 feature。
4. 输出结构化结果，一行输入对应一行输出，不要 Markdown，不要解释性段落。
5. 中文说明要面向风控/模型/数据分析人员，简洁但具体。

每行输出字段必须是：
{
  "feature": "变量名，必须与输入一致",
  "time_window_cn": "时间窗口中文说明；根据 has_time_window、time_window、time_window_unit 生成，例如：近14天、近3个月；若无固定窗口则写全历史/无固定窗口",
  "indicator_category_cn": "所属指标大类，例如：收入-金额统计、支出-占比统计、余额-时序统计、借贷-机构统计",
  "source_function_cn": "来源函数中文角色说明",
  "input_data_cn": "使用的输入字段和含义",
  "processing_logic_cn": "加工逻辑，包括筛选、时间窗口、分组或中间处理",
  "calculation_logic_cn": "计算方式，用自然语言说明表达式或聚合方法",
  "lineage_summary_cn": "一句话血缘总结：原始数据 -> 处理 -> 计算 -> 输出变量"
}

注意：
- 输入 facts 里可能包含 source_function，它只作为解释依据。
- 输入 facts 里的 time_window、time_window_unit、has_time_window 用于生成 time_window_cn。
- 最终输出不能包含 source_function 这个原始技术字段。
- 最终输出不能包含 uncertainty_cn 或 llm_confidence。

输入 facts：
<PASTE_BATCH_HERE>
```

## Good Output Style

For `bank_txn_expense_automotive_sum_14d`:

```json
{"feature":"bank_txn_expense_automotive_sum_14d","time_window_cn":"近14天","indicator_category_cn":"支出-金额统计","source_function_cn":"按支出类型统计金额","input_data_cn":"使用交易金额 amount、交易类型 tag_level2、距样本日天数 trac_days","processing_logic_cn":"筛选 Automotive 类型支出，并限定在近14天窗口内","calculation_logic_cn":"对筛选后的交易金额求和","lineage_summary_cn":"原始交易流水 -> 支出类型和时间窗口筛选 -> 金额求和 -> 输出近14天 Automotive 支出总额变量"}
```
