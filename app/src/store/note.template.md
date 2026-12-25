{{frontmatter}}

# {{title}}

> {{summary}}

## 信息表

| 项 | 值 |
| --- | --- |
| 来源 | {{origin}} |
| 捕获时间 | {{captured}} |
{{#if channel}}| 博主 | {{channel}} |
{{/if}}{{#if duration}}| 时长 | {{duration}} |
{{/if}}{{#if resolution}}| 分辨率 | {{resolution}} |
{{/if}}{{#if media}}| {{mediaLabel}} | {{media}} |
{{/if}}{{#if audio}}| 原声 | {{audio}} |
{{/if}}{{#if clips}}| AI 分片 | {{clips}} |
{{/if}}{{#if imageFile}}| 原图 | {{imageFile}} |
{{/if}}
{{#if flow}}
## 内容流程

```mermaid
{{flow}}
```

{{/if}}
{{#if points}}
## 要点

{{points}}

{{/if}}
## 全文

{{body}}

{{#if visionBody}}
## 🎬 画面速览

{{visionBody}}

{{/if}}
{{#if frames}}
## 🖼️ 关键帧

{{frames}}
{{/if}}
