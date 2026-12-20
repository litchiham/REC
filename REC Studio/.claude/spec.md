# BUAA-spec-REC — Specification

- Version: 0.1.0
- Status: Draft
- License: MIT

## 1. Project Overview

### 1.1 Background

对于希望自主学习的学生，课堂录播存在以下问题：

- 视频时长较长，学习效率较低。
- 直接阅读教材可能遗漏教师额外讲授的内容。
- 普通 AI 摘要可能遗漏知识点、公式、推导及例题。
- 语音、PPT 和板书之间缺乏统一的信息组织。

### 1.2 Objective

BUAA-spec-REC 是一个面向北航学生的本地化、开源课程
资源处理软件。

软件从 BUAA SPOC 或本地录播中提取语音、PPT 和板书，
通过多模态大语言模型进行内容理解与重构，生成完整、
可追溯、适合自主学习的教案。

最终教案以文字和 LaTeX 公式为主体，嵌入原始 PPT，
通过链接引用板书图像，并保留原始音视频供用户查阅。

本项目的核心目标是压缩信息冗余，而非压缩知识本身。

### 1.3 Design Principles

1. Completeness（完整性）
   尽可能保留课堂中具有学习价值的知识。

2. Faithfulness（忠实性）
   忠实于教师实际讲授的内容，不虚构知识及公式。

3. Traceability（可追溯性）
   教案内容能够追溯至原始课程资源。

4. Readability（可读性）
   输出适合连续阅读和自主学习的教案，而非简单逐字稿。

5. Local-first（本地优先）
   软件运行、资源存储和预处理均在用户本地完成。
   用户授权的 LLM API 调用除外。

6. BYOK（Bring Your Own Key）
   用户自行选择并提供多模态 LLM API。

7. Portability（可移植性）
   导出的教案不应依赖 BUAA-spec-REC 才能阅读。

8. Modularity（模块化）
   各处理阶段能够独立执行、检查和重新运行。


## 2. Project Scope

### 2.1 Organization Decisions

| Item | Decision |
| --- | --- |
| Project Name | BUAA-spec-REC |
| License | MIT |
| Target Users | BUAA Students |
| Target Platform | Windows First |
| User Interface | CLI + Local WebUI |
| Course Source | BUAA SPOC + Local Recordings |
| ASR | Local Inference Only |
| Blackboard ROI | Automatic Detection + Manual Correction |
| LLM | User-provided Multimodal API |
| Storage | Local File System |
| Central Server | None |

MIT 协议仅适用于项目自身有权授权的代码，不适用于
用户获取的课程资源及具有独立许可证的第三方组件。

### 2.2 In Scope

- BUAA SPOC 登录、课程浏览及录播获取。
- 本地课程视频导入。
- 原始音视频资源存档。
- 本地语音识别。
- PPT 及其他投屏内容提取。
- 黑板区域检测及手动校正。
- 有效板书图像提取。
- 多模态课程信息对齐。
- 数学公式 LaTeX 转写。
- 自学教案生成。
- 原始资源引用及查阅。
- 教案阅读及导出。
- 任务管理、缓存及断点恢复。

### 2.3 Out of Scope

- 在线 AI 答疑。
- RAG 及课程知识库。
- 自动生成试题。
- 学习计划管理。
- 学生社交及资源分享平台。
- 云端存储及同步服务。
- 自建大语言模型推理服务。
- 自行训练基础模型。
- 生成式板书修复及超分辨率。
- 其他在线教学平台适配。
- 自动完成课程考核。
- 绕过平台访问控制或下载限制。


## 3. Terminology

### 3.1 Course

一门完整课程，由若干 Lecture 组成。

### 3.2 Lecture

一次完整的课堂授课记录。

Lecture 是课程资源存储、任务处理及教案生成的基本单位。

### 3.3 Segment

Lecture 中的一段连续时间区间。

Segment 包含对应时间范围内的语音转录、PPT 和板书，
是多模态模型处理的基本单位。

### 3.4 Teacher Stream

记录教师、黑板及教室环境的视频流。

当前版本主要面向固定机位的教师流。

### 3.5 Presentation Stream

记录教师投屏内容的视频流。

内容可能包括 PPT、PDF、网页、代码及其他教学材料。

### 3.6 Transcript

带有原始课程时间戳的语音转录文本。

### 3.7 Board ROI

教师流中对应物理黑板的感兴趣区域。

一个教师流可以包含多个 Board ROI。

### 3.8 Board Crop

从 Board ROI 中提取的板书图像。

可以是单帧裁剪，也可以是基于真实观测进行的多帧融合结果。

### 3.9 Lecture IR

Lecture Intermediate Representation。

用于描述课程中语音、PPT、板书及其时间关系的中间表示。

### 3.10 Learning Material

由课程原始资源生成的结构化自学教案。


## 4. User Workflow

### 4.1 Initial Configuration

用户首次使用软件时，应能够：

1. 设置本地课程资源存储位置。
2. 配置多模态 LLM API。
3. 测试 API 的连接及图像输入能力。
4. 安装或配置本地 ASR 模型。
5. 检查本地运行环境及必要依赖。

用户配置应能够持久化。

敏感凭据不得以明文形式出现在普通配置文件或日志中。

### 4.2 Course Acquisition

用户可以通过以下方式创建 Lecture：

#### Mode A: BUAA SPOC

1. 用户自行在浏览器中完成登录，并向软件导入已有会话。
2. 浏览有权访问的课程。
3. 选择一节或多节录播。
4. 获取并保存对应课程资源。

#### Mode B: Local Import

1. 选择本地教师流视频。
2. 选择本地 PPT 流视频（如有）。
3. 选择独立音频文件（如有）。
4. 设置课程名称及相关元数据。
5. 必要时校正不同资源之间的时间偏移。

软件应支持只有教师流或只有 PPT 流的课程。

资源缺失时，应明确提示，而非虚构缺失内容。

### 4.3 Preprocessing

软件执行以下处理：

1. 检查音视频资源及其完整性。
2. 提取或选择有效音轨。
3. 执行本地语音识别。
4. 提取有效 PPT 页面。
5. 自动检测黑板 ROI。
6. 允许用户校正黑板 ROI。
7. 提取有效板书图像。
8. 构建统一的课程时间轴。

### 4.4 Material Generation

1. 检查可用的预处理资源。
2. 将课程划分为适合模型处理的 Segment。
3. 调用用户提供的多模态 LLM。
4. 提取并整理具有学习价值的课堂知识。
5. 转写数学公式。
6. 建立正文与原始资源之间的引用关系。
7. 生成结构化教案。
8. 检查输出完整性及资源引用有效性。

### 4.5 Reading and Export

用户可以：

- 在 Local WebUI 中阅读生成的教案。
- 阅读渲染后的 LaTeX 公式。
- 查看正文中嵌入的 PPT。
- 点击链接查看对应板书。
- 定位原始视频及音频片段。
- 查看原始语音转录。
- 导出教案及其关联资源。

### 4.6 Execution Modes

#### Automatic Mode

在必要配置及 ROI 确认完成后，自动执行完整处理流程。

#### Manual Mode

允许用户独立执行以下处理阶段：

- Acquisition
- ASR
- PPT Extraction
- Blackboard Extraction
- Timeline Construction
- Material Generation
- Export

用户不应被强制执行完整流程。


## 5. Functional Requirements

### 5.0 Priority Definition

- P0: 必须实现，属于核心功能。
- P1: 正式版本应具备的增强功能。
- P2: 后续版本的可选功能。

### 5.1 Acquisition

| ID | Requirement | Priority |
| --- | --- | --- |
| ACQ-01 | 支持导入已有登录会话（Cookie/Token） | P0 |
| ACQ-02 | 获取用户有权访问的课程及录播列表 | P0 |
| ACQ-03 | 保存教师流、PPT 流及可用音轨 | P0 |
| ACQ-04 | 支持本地单流及双流录播导入 | P0 |
| ACQ-05 | 保存可用的课程元数据 | P0 |
| ACQ-06 | 支持下载中断后的恢复或重新执行 | P0 |
| ACQ-07 | 支持批量下载及处理 | P1 |
| ACQ-08 | 检测重复下载的课程资源 | P1 |

#### Constraints

- 不绕过身份认证及平台访问控制。
- 不绕过平台明确设置的资源保存限制。
- 软件不得接收、存储或提交用户密码；只使用用户导入的会话。
- 不以降低分辨率为代价节省存储空间。
- 不修改或覆盖用户导入的原始视频文件。
- 尽可能保留原始媒体时间信息。
- 仅处理用户有权访问及保存的课程资源。

### 5.2 Audio and ASR

| ID | Requirement | Priority |
| --- | --- | --- |
| ASR-01 | 语音识别必须在本地执行 | P0 |
| ASR-02 | 支持中文及课堂中混合出现的英文术语 | P0 |
| ASR-03 | 输出带时间戳的语音转录 | P0 |
| ASR-04 | 支持 CPU 推理 | P0 |
| ASR-05 | 保留未经 LLM 修改的原始转录 | P0 |
| ASR-06 | 支持 GPU 加速 | P1 |
| ASR-07 | 支持专业术语辅助识别或纠错 | P1 |
| ASR-08 | 允许用户修改转录结果 | P1 |

#### Constraints

- ASR 的任务是忠实转录，而非总结。
- 静音移除及音频分段不得破坏原始课程时间坐标。
- LLM 修正后的转录不得覆盖原始转录。
- 不得默认向第三方服务上传原始音频。
- 无法可靠识别的内容应保留不确定性信息。
- 当存在多个音轨时，应允许选择有效音轨。

### 5.3 PPT Extraction

| ID | Requirement | Priority |
| --- | --- | --- |
| PPT-01 | 从 PPT 流中提取有效教学画面 | P0 |
| PPT-02 | 去除重复及近似重复画面 | P0 |
| PPT-03 | 保留具有新增教学信息的动画状态 | P0 |
| PPT-04 | 保留原始有效图像分辨率 | P0 |
| PPT-05 | 记录页面出现时间及持续区间 | P0 |
| PPT-06 | 支持非传统 PPT 投屏内容 | P0 |
| PPT-07 | 支持用户修改及补充提取结果 | P1 |

#### Constraints

- 不得将鼠标移动等无意义变化视为新页面。
- 不得仅因局部变化面积较小而忽略新增公式或文字。
- 同一页面多次出现时，应保留其时间关联。
- 不要求将原始 PPT 重建为可编辑幻灯片。
- 不要求在本阶段完成 OCR。

### 5.4 Blackboard Extraction

| ID | Requirement | Priority |
| --- | --- | --- |
| BRD-01 | 自动检测教师流中的黑板 ROI | P0 |
| BRD-02 | 支持手动校正 ROI | P0 |
| BRD-03 | 支持同一画面中的多个黑板 ROI | P0 |
| BRD-04 | 提取具有有效知识内容的板书图像 | P0 |
| BRD-05 | 尽可能保留擦除前的有效板书 | P0 |
| BRD-06 | 去除冗余板书图像 | P0 |
| BRD-07 | 保存对应时间戳及来源信息 | P0 |
| BRD-08 | 不得生成或虚构缺失笔迹 | P0 |
| BRD-09 | 自动识别失败时允许完全手动配置 | P0 |
| BRD-10 | 尽可能消除教师遮挡 | P1 |
| BRD-11 | 支持用户检查及补充 Board Crop | P1 |
| BRD-12 | 支持具体内容区域的局部 Crop | P2 |

#### Objectives

在尽可能保证板书信息完整性的前提下：

- 减少提取图像数量。
- 提高笔迹清晰度。
- 减少教师遮挡。
- 减少无意义的背景区域。
- 降低后续多模态 LLM 的视觉输入规模。

#### Constraints

- 当前版本主要面向固定机位。
- 必须保留原始教师流。
- 不得使用生成式模型补全缺失公式。
- 不得将尚未观测到的笔迹视为真实板书。
- 多帧融合不得无标记地混合不同时期的板书内容。
- 发生擦除、修改或覆盖时，应尽可能保留旧内容。
- 图像不足以识别时，应明确保留不确定性。

#### Board Crop Metadata

每个 Board Crop 至少应包含：

- 唯一资源 ID。
- 所属 Lecture。
- 所属 Board ROI。
- 来源时间戳或时间区间。
- 图像文件引用。
- 来源类型：单帧裁剪或多帧融合。

多帧融合结果应保留必要的来源信息。

### 5.5 Timeline and Alignment

| ID | Requirement | Priority |
| --- | --- | --- |
| TML-01 | 建立统一的课程时间坐标 | P0 |
| TML-02 | 对齐语音、PPT 和板书资源 | P0 |
| TML-03 | 支持不同媒体流的时间偏移 | P0 |
| TML-04 | 支持根据时间区间查询关联资源 | P0 |
| TML-05 | 支持缺失模态 | P0 |
| TML-06 | 支持用户手动校正时间偏移 | P1 |

#### Constraints

- 所有时间信息均应能够映射回原始媒体。
- 不得假设不同视频流的起始时间天然一致。
- 不得因语音静音删除而改变时间轴。
- Segment 边界不应限制跨 Segment 的知识关联。

### 5.6 Multimodal LLM

| ID | Requirement | Priority |
| --- | --- | --- |
| LLM-01 | 支持用户配置 API Key、Base URL、Model | P0 |
| LLM-02 | 支持文字与图像联合输入 | P0 |
| LLM-03 | 支持 API 连通性及能力测试 | P0 |
| LLM-04 | 理解并融合语音、PPT 和板书信息 | P0 |
| LLM-05 | 将数学公式转写为 LaTeX | P0 |
| LLM-06 | 保留有效知识及教师额外补充 | P0 |
| LLM-07 | 为生成内容建立资源引用 | P0 |
| LLM-08 | 标记无法确认的内容及公式 | P0 |
| LLM-09 | 区分课堂内容与 AI 自行补充 | P0 |
| LLM-10 | 支持长课程分段处理 | P0 |
| LLM-11 | 检查教案知识覆盖情况 | P1 |
| LLM-12 | 支持自定义教案风格及 Prompt | P1 |
| LLM-13 | 支持不同模型服务提供商 | P1 |

#### Input

LLM 的主要输入包括：

- 带时间戳的语音转录。
- PPT 图像。
- Board Crop。
- 对应资源 ID。
- 必要的相邻 Segment 上下文。

默认不向 LLM 发送完整原始音视频。

#### Content Requirements

LLM 应尽可能保留：

- 概念及定义。
- 定理及性质。
- 公式及适用条件。
- 证明。
- 数学推导。
- 例题及解题过程。
- 图示及实验现象。
- 教师对知识点的解释。
- 教师额外讲授的内容。
- 易错点及注意事项。
- 教师明确给出的考试提示。
- 作业及其他教学要求。

#### Constraints

- 不得为了缩短教案而任意删除有效知识。
- 不得虚构教师未讲授的内容。
- 不得虚构公式、证明、例题或考试要求。
- AI 自行补充的解释必须明确标注。
- 对无法可靠识别的公式应标注不确定性。
- 不得生成不存在的资源引用。
- 不应通过递归摘要造成逐层知识丢失。
- 不得静默丢弃超出模型上下文限制的内容。

### 5.7 Learning Material

| ID | Requirement | Priority |
| --- | --- | --- |
| MAT-01 | 生成结构化 Markdown 教案 | P0 |
| MAT-02 | 支持 LaTeX 数学公式 | P0 |
| MAT-03 | 在正文中嵌入相关 PPT 图像 | P0 |
| MAT-04 | 通过链接引用原始板书 | P0 |
| MAT-05 | 支持原始课程时间戳引用 | P0 |
| MAT-06 | 提供目录及章节导航 | P0 |
| MAT-07 | 区分教师讲授与 AI 补充 | P0 |
| MAT-08 | 标记不确定及缺失内容 | P0 |
| MAT-09 | 检查公式及资源引用有效性 | P0 |
| MAT-10 | 支持用户编辑教案 | P1 |
| MAT-11 | 支持全文检索 | P1 |

#### Presentation Principles

教案正文应当以连续阅读为主要交互方式。

- 文字及公式构成主体。
- PPT 作为正文插图。
- 板书内容尽可能转写为文字及 LaTeX。
- 原始板书以链接形式关联到相关正文。
- 无法准确转写的图形可直接嵌入正文。
- 原始音频及视频不作为正文的主要组成部分。
- 原始音视频通过时间戳引用供用户查阅。

教案不是逐字稿，也不是简略的知识提纲。

教案允许重新组织教师的表达，但不得因此改变知识含义。

### 5.8 Export

| ID | Requirement | Priority |
| --- | --- | --- |
| EXP-01 | 导出 Markdown | P0 |
| EXP-02 | 导出独立可阅读的 HTML | P0 |
| EXP-03 | 保留 LaTeX 公式渲染能力 | P0 |
| EXP-04 | 保留 PPT 及板书资源引用 | P0 |
| EXP-05 | 支持离线阅读导出的 HTML | P0 |
| EXP-06 | 支持完整课程档案导出 | P0 |
| EXP-07 | 支持 PDF 导出 | P1 |
| EXP-08 | 支持不包含原始音视频的轻量教案导出 | P1 |

#### Constraints

- 导出结果不应依赖正在运行的 BUAA-spec-REC。
- 导出结果不应依赖 LLM API 持续可用。
- 导出结果应使用可移植的资源引用。
- 轻量导出必须明确标记未包含的资源。
- 不得在导出时嵌入 API Key 或登录凭据。

### 5.9 Task Management

| ID | Requirement | Priority |
| --- | --- | --- |
| TSK-01 | 支持独立执行各处理阶段 | P0 |
| TSK-02 | 持久化各阶段的中间产物 | P0 |
| TSK-03 | 支持任务中断及恢复 | P0 |
| TSK-04 | 支持失败阶段或子任务重试 | P0 |
| TSK-05 | 显示任务状态及进度 | P0 |
| TSK-06 | 记录错误及运行日志 | P0 |
| TSK-07 | 支持取消正在执行的任务 | P0 |
| TSK-08 | 更改配置后仅重新执行受影响阶段 | P1 |
| TSK-09 | 记录 API 使用量及可估算费用 | P1 |
| TSK-10 | 支持用户设置 API 消耗上限 | P1 |
| TSK-11 | 支持多 Lecture 任务队列 | P1 |

#### Constraints

- 单次 API 调用失败不得导致全部处理结果丢失。
- 已完成的有效产物应能够被复用。
- 失败任务不得被标记为成功。
- 不完整的教案不得被标记为完整。
- 任务重试必须有限制。
- 已发出的 API 请求可能产生无法撤销的费用。
- 重新执行不得无提示地覆盖用户手动修改的内容。

### 5.10 User Interface

| ID | Requirement | Priority |
| --- | --- | --- |
| UI-01 | 提供 CLI | P0 |
| UI-02 | 提供 Local WebUI | P0 |
| UI-03 | 提供课程及 Lecture 列表 | P0 |
| UI-04 | 提供模型配置界面 | P0 |
| UI-05 | 提供黑板 ROI 校正界面 | P0 |
| UI-06 | 提供任务状态及进度展示 | P0 |
| UI-07 | 提供教案阅读界面 | P0 |
| UI-08 | 支持查看原始板书 | P0 |
| UI-09 | 支持定位原始音视频 | P0 |
| UI-10 | 支持查看及检查中间产物 | P1 |

#### Constraints

- Local WebUI 默认仅在本地访问。
- 不要求用户注册额外的软件账号。
- CLI 和 Local WebUI 应具有一致的处理行为。
- 核心处理能力不得依赖图形界面。


## 6. Output Specification

### 6.1 Information Hierarchy

课程资源分为三个层级：

#### Layer 1: Raw Assets

原始课程档案：

- Teacher Video
- Presentation Video
- Audio
- Course Metadata

该层级是课程信息的原始来源。

#### Layer 2: Extracted Assets

预处理及结构化资源：

- Original Transcript
- Presentation Images
- Blackboard Crops
- Board ROI Information
- Lecture Timeline
- Lecture IR

该层级应能够独立检查、编辑和重新使用。

#### Layer 3: Learning Material

最终学习资源：

- Markdown
- HTML
- LaTeX Equations
- Embedded PPT Images
- Blackboard References
- Source References
- Optional PDF

该层级是用户主要阅读的内容。

上层处理不得破坏下层原始资源。

### 6.2 Learning Material Structure

教案应根据课程实际内容组织。

典型结构包括：

1. 课程标题。
2. 课程元数据。
3. 章节目录。
4. 知识正文。
5. 定义、定理及公式。
6. 证明及推导。
7. 例题及解题过程。
8. PPT 插图。
9. 板书引用。
10. 教师额外补充。
11. 易错点及考试提示。
12. 不确定内容标记。
13. 原始资源引用。

不要求每节课程具有完全相同的章节结构。

不得为了满足模板而生成原课程不存在的内容。

### 6.3 Resource Presentation

| Resource | Presentation |
| --- | --- |
| Spoken Knowledge | 转写并融入正文 |
| Mathematical Formula | LaTeX |
| PPT | 嵌入正文 |
| Blackboard Text | 转写并融入正文 |
| Blackboard Formula | LaTeX |
| Blackboard Diagram | 链接引用或必要时嵌入 |
| Blackboard Crop | 原始图像链接 |
| Original Transcript | 独立档案 |
| Original Audio | 存档及时间戳引用 |
| Original Video | 存档及时间戳引用 |
| AI Supplement | 明确标记的补充内容 |

### 6.4 Resource References

生成的教案应支持以下引用类型：

- Presentation Reference
- Blackboard Reference
- Transcript Reference
- Audio Reference
- Video Reference

每个引用应当指向真实存在的资源。

对于时间相关资源，应能够定位对应课程时间。

完整课程档案中的引用应在档案整体迁移后继续有效。

轻量导出中未包含的资源应明确显示为不可用。

### 6.5 Lecture Package

每节 Lecture 应能够作为一个独立、可移植的课程档案。

完整档案至少包含：

- 课程元数据。
- 原始音视频。
- 原始语音转录。
- 提取的 PPT。
- 提取的板书。
- 时间对齐信息。
- 生成的 Markdown 教案。
- 可离线阅读的 HTML 教案。

具体文件名称、目录结构及数据 Schema
由 ARCHITECTURE.md 定义。


## 7. Non-functional Requirements

### 7.1 Correctness

- 不得虚构原始课程内容。
- 数学公式应尽可能保持正确。
- 资源引用必须有效或明确标记为不可用。
- 无法确认的信息必须显式标记。
- 不得将处理失败伪装为处理成功。

### 7.2 Performance

- 应避免不必要的重复视频解码。
- 应避免重复执行已有有效结果的 ASR。
- 应减少冗余图像及 LLM 请求。
- 应避免在内存中加载完整长视频。
- 应支持无独立显卡的 Windows 计算机。
- 不应强制用户安装 GPU 推理环境。

具体性能指标由后续基准实验确定。

### 7.3 Reliability

- 支持长时间运行任务。
- 支持网络异常及 API 限流处理。
- 支持任务中断后的恢复。
- 应避免中间产物损坏。
- 任务失败不得破坏原始课程资源。
- 软件异常退出后应能够识别任务状态。

### 7.4 Privacy

- 不设置中心服务器。
- 不接收用户密码；会话信息仅保存在本地，不上传。
- 不收集用户的课程资源。
- 不默认启用遥测。
- ASR 必须在本地执行。
- 原始音视频默认保存在本地。
- 调用第三方 LLM 前应明确告知上传的数据类型。
- 用户应确认其具有处理及上传相关课程内容的权限。

### 7.5 Security

- API Key 不得出现在日志中。
- API Key 不得纳入版本控制。
- 登录会话信息不得公开。
- 敏感信息应通过安全方式存储。
- LLM 输出及外部课程数据均视为不可信输入。
- 不得直接执行 LLM 输出的代码或命令。
- HTML 导出应防止不可信内容导致脚本执行。
- Local WebUI 不得默认暴露至公网。
- 模型 API 请求应具有明确的目标地址。

### 7.6 Cost Control

- API 调用必须由用户主动配置并授权。
- 不得静默切换至其他付费模型。
- 不得进行无限次 API 重试。
- 应尽可能缓存可复用的模型输出。
- 应避免发送冗余图像。
- 应记录模型返回的可用 Token 使用信息。
- 费用无法准确计算时，不得提供虚假的精确费用。

### 7.7 Maintainability

- 各功能模块应能够独立测试。
- 公共数据格式应具有明确规范。
- 中间产物应能够独立检查。
- 模型及处理算法应能够替换。
- Prompt 应具有版本管理能力。
- 核心功能不应与特定 LLM 厂商强绑定。
- 核心功能不应与 BUAA SPOC 平台强绑定。

### 7.8 Portability

- 优先支持 Windows。
- 导出资源应支持整体迁移。
- 不应在导出文件中依赖绝对路径。
- 应尽可能采用开放、通用的数据格式。
- HTML 教案应能够在常见浏览器中离线阅读。


## 8. Evaluation and Acceptance Criteria

### 8.1 Evaluation Philosophy

软件的目标不是生成尽可能短的教案，而是在保留
有效课堂知识的前提下提高学习效率。

主要评价指标包括：

1. Knowledge Recall
2. Faithfulness
3. Formula Accuracy
4. Blackboard Coverage
5. PPT Coverage
6. Traceability
7. Learning Efficiency
8. Processing Cost

### 8.2 Knowledge Recall

知识召回率定义为：

$$
R_k = \frac{|K_{covered}|}{|K_{reference}|}
$$

其中：

- $K_{reference}$：人工标注的原课程知识点集合。
- $K_{covered}$：教案中正确保留的参考知识点集合。

知识点应尽可能采用独立、可验证的最小知识单元。

模型自检不能替代人工评估。

### 8.3 Faithfulness

事实错误率定义为：

$$
E_k = \frac{N_{incorrect}}{N_{generated}}
$$

其中：

- $N_{incorrect}$：错误或无依据的生成知识点数量。
- $N_{generated}$：接受评估的生成知识点总数。

明确标记的 AI 补充内容应与课堂来源内容分别评估。

### 8.4 ASR Accuracy

中文语音识别主要使用 Character Error Rate：

$$
CER = \frac{S+D+I}{N}
$$

其中：

- $S$：替换字符数量。
- $D$：删除字符数量。
- $I$：插入字符数量。
- $N$：参考转录字符数量。

除整体 CER 外，还应关注：

- 专业术语准确率。
- 英文术语识别准确率。
- 数字及口述公式准确率。
- 时间戳对齐误差。

### 8.5 Formula Accuracy

公式准确率定义为：

$$
A_f = \frac{N_{correct}}{N_{reference}}
$$

其中：

- $N_{correct}$：正确保留的参考公式数量。
- $N_{reference}$：参考公式总数。

公式评价应基于数学语义等价性，而非单纯比较
LaTeX 字符串是否一致。

同时应独立统计：

- 遗漏公式。
- 错误公式。
- 虚构公式。
- 标记为不确定的公式。

### 8.6 Blackboard Coverage

板书覆盖率定义为：

$$
R_b = \frac{|B_{covered}|}{|B_{reference}|}
$$

其中：

- $B_{reference}$：人工标注的有效板书内容集合。
- $B_{covered}$：提取图像中能够清晰查阅的内容集合。

板书提取的优化目标为：

$$
\min_{\mathcal{F}} |\mathcal{F}|
$$

$$
\text{s.t.}\quad R_b(\mathcal{F}) \geq 1-\varepsilon
$$

其中：

- $\mathcal{F}$：提取的 Board Crop 集合。
- $\varepsilon$：允许的板书信息遗漏比例。

在保证覆盖率的前提下，应尽可能减少冗余图像。

不得仅通过图像相似度评价知识覆盖率。

### 8.7 PPT Coverage

PPT 覆盖率定义为：

$$
R_p = \frac{|P_{covered}|}{|P_{reference}|}
$$

其中：

- $P_{reference}$：具有独立教学价值的投屏状态集合。
- $P_{covered}$：正确提取的参考投屏状态集合。

具有新增教学信息的 PPT 动画状态应纳入评价。

### 8.8 Traceability

资源引用有效率定义为：

$$
R_t = \frac{N_{valid}}{N_{references}}
$$

完整课程档案中的资源引用有效率应达到 100%。

此外，应通过抽样人工检查判断引用是否真正支持
对应正文内容。

仅文件存在不代表引用语义正确。

### 8.9 Learning Efficiency

学习时间压缩比定义为：

$$
C_t = \frac{T_{video}}{T_{learning}}
$$

其中：

- $T_{video}$：原始课程视频时长。
- $T_{learning}$：使用生成教案完成学习的实际耗时。

不得仅根据教案字数推断真实学习效率。

应在学习效果相当的前提下比较学习时间。

### 8.10 Processing Cost

应记录以下处理成本：

- 总处理时间。
- ASR 处理时间。
- 图像提取时间。
- LLM 调用时间。
- API 请求次数。
- Token 使用量。
- 可获得或估算的 API 费用。
- 本地存储占用。

### 8.11 Preliminary Quality Targets

以下为暂定实验目标，而非已验证的性能承诺。

| Metric | Preliminary Target |
| --- | --- |
| Knowledge Recall | >= 95% |
| Blackboard Coverage | >= 95% |
| PPT Coverage | >= 98% |
| Formula Accuracy | >= 95% |
| Faithfulness Error Rate | <= 2% |
| Resource Reference Validity | 100% |
| Learning Time Compression | >= 3x |

ASR 准确率、运行速度、存储及 API 成本目标
应根据真实课程数据及基准实验进一步确定。

### 8.12 System Acceptance

正式版本至少应通过以下验收：

- 能够从 BUAA SPOC 获取一节允许保存的完整课程。
- 能够导入本地双流录播。
- 能够在 CPU 环境中完成语音识别。
- 能够自动检测并手动校正黑板 ROI。
- 能够提取有效 PPT 和板书图像。
- 能够使用统一时间轴对齐三种信息。
- 能够调用用户配置的多模态 LLM。
- 能够生成包含 LaTeX、PPT 和板书引用的教案。
- 能够查阅原始音视频。
- 能够在任务失败后恢复有效处理进度。
- 能够独立执行各处理阶段。
- 能够离线阅读导出的 HTML 教案。
- 完整课程档案迁移后资源引用仍然有效。
- 所有 P0 需求均具有对应测试或人工验收记录。


## 9. Development Milestones

### M0 — Feasibility Study

目标：验证关键技术的可行性。

- 调查 BUAA SPOC 录播资源结构。
- 获取具有合法处理权限的测试课程。
- 比较本地 ASR 模型。
- 验证 PPT 页面提取。
- 验证自动黑板 ROI 检测。
- 验证板书关键帧提取。
- 验证多模态 LLM 的公式转写及内容融合能力。

Exit Criteria:

使用真实课程数据验证主要处理环节，
确定各模块的基本技术路线。

### M1 — Local Processing Pipeline

目标：实现本地录播到自学教案的最小完整闭环。

- 本地录播导入。
- 本地 ASR。
- PPT 提取。
- 黑板 ROI 检测及校正。
- 板书提取。
- 课程时间轴。
- LLM 接口。
- Markdown 教案生成。
- CLI。

Exit Criteria:

能够通过 CLI 将一节本地录播转换为
带有 PPT、LaTeX 和板书引用的 Markdown 教案。

### M2 — SPOC Integration

目标：实现 BUAA SPOC 资源获取。

- 正常登录。
- 课程浏览。
- 录播选择。
- 双流资源获取。
- 课程元数据保存。
- 下载恢复。
- 原始资源归档。

Exit Criteria:

能够将 SPOC 获取的课程直接接入 M1 流水线。

### M3 — Local WebUI

目标：提供普通学生可使用的本地图形界面。

- 首次配置。
- 课程管理。
- ROI 校正。
- 任务管理。
- 处理进度展示。
- 中间产物查看。
- 教案阅读。
- 板书查阅。
- 原始音视频定位。
- HTML 导出。

Exit Criteria:

用户无需使用 CLI 即可完成主要课程处理流程。

### M4 — Quality Improvement

目标：提高内容完整性、准确性和处理效率。

- ASR 专业术语纠错。
- PPT 动画状态识别优化。
- 教师遮挡消除。
- 板书擦除事件检测优化。
- 多模态知识融合优化。
- 教案完整性检查。
- API 成本优化。
- 缓存及增量处理。
- 建立人工标注的测试集。
- 执行质量及性能基准实验。

Exit Criteria:

完成主要评价指标的实测，
记录已知局限并确定正式发布标准。

### M5 — Release

目标：发布可供北航学生独立使用的软件。

- Windows 安装及运行方式。
- 依赖及模型安装说明。
- 用户文档。
- 开发者文档。
- 自动化测试。
- 已知问题说明。
- 第三方许可证说明。
- MIT License。

Exit Criteria:

通过所有 P0 需求验收及主要系统验收。


## 10. Open Questions

以下问题尚待真实课程数据及技术实验确定：

1. BUAA SPOC 的身份认证及录播资源获取方式。
2. 教师流及 PPT 流的实际媒体格式。
3. 不同媒体流之间的同步机制。
4. 教师流的实际分辨率及板书清晰度。
5. 是否存在滑动黑板及特殊教室布局。
6. 本地 ASR 模型的最终选型。
7. 自动黑板 ROI 检测的可靠性。
8. 板书提取及遮挡处理的具体策略。
9. Lecture Segment 的划分策略。
10. 多模态 LLM 的最低能力要求。
11. 教案完整性检查的具体方法。
12. API 成本及处理时间的合理范围。
13. Windows 软件打包及分发方式。
14. 正式版本的定量质量验收阈值。


## 11. Related Documents

| Document | Responsibility |
| --- | --- |
| `.claude/spec.md` | 项目目标、功能需求及验收标准 |
| `.claude/ARCHITECTURE.md` | 技术架构、数据结构及模块接口 |
| `.claude/AGENTS.md` | AI 编程助手的开发约束 |
| `.claude/memo.md` | 进度与决策日志 |
| LICENSE | 项目代码许可证 |

SPEC.md 定义软件应该实现什么。

ARCHITECTURE.md 定义软件如何实现这些需求。

AGENTS.md 定义 AI 编程助手在开发过程中必须遵守的规则。

实现方式可以在不违反 SPEC 的前提下进行调整。

任何改变项目目标、功能边界或公共行为的修改，
均应首先更新 SPEC，并由项目维护者确认。