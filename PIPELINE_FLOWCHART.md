# Malay Dictionary PDF Processing Pipeline - Complete Flowchart

```mermaid
flowchart TD
    Start([🚀 Pipeline Start]) --> Args[📋 Parse Arguments]
    
    Args --> FullMode{🔍 Full Mode?<br/>--full flag}
    FullMode -->|Yes| LetterLoop[📚 Letter-by-Letter Processing<br/>A-Z (26 letters)]
    FullMode -->|No| CustomRange[📄 Custom Page Range<br/>--start --end]
    
    %% Letter-by-Letter Processing
    LetterLoop --> LetterInit[🔤 Initialize Letter Processing<br/>Letter Ranges:<br/>A: 2-255, B: 256-609<br/>C: 610-792, etc.]
    LetterInit --> CreateFolders[📁 Create Output Folders<br/>extracted_entries/<br/>extraction_metadata/<br/>parsed_data/<br/>final_entries/]
    CreateFolders --> LetterExtract[⚡ Letter Extraction]
    
    %% Custom Range Processing
    CustomRange --> ExtractOnly{🎯 Extract Only?<br/>--extract-only}
    ExtractOnly -->|Yes| SingleExtract[⚡ Single Range Extraction]
    ExtractOnly -->|No| FullPipeline[🔄 Full Pipeline Processing]
    
    %% EXTRACTION PHASE
    LetterExtract --> ChunkSplit[📊 Chunk Processing<br/>Split pages into chunks<br/>~45 pages per chunk]
    SingleExtract --> ChunkSplit
    FullPipeline --> ChunkSplit
    
    ChunkSplit --> SafeBoundary[🔒 Safe Chunk Boundaries<br/>Avoid splitting entries<br/>across chunks]
    SafeBoundary --> ParallelExtract[⚡ Parallel Extraction<br/>8 CPU cores<br/>Ultra-fast processing]
    
    ParallelExtract --> PDFOpen[📖 Open PDF<br/>with PyMuPDF]
    PDFOpen --> PageLoop[🔄 Process Each Page]
    
    PageLoop --> ExtractText[📝 Extract Text Spans<br/>+ Font metadata<br/>+ Position data<br/>+ Bold/Italic flags]
    
    ExtractText --> MainTermCheck{🎯 Main Term?<br/>Bold + Left margin<br/>x < 100}
    
    %% Main Term Processing
    MainTermCheck -->|Yes| SavePrevious[💾 Save Previous Entry<br/>if exists]
    MainTermCheck -->|No| ContentType{📍 Content Type?}
    
    SavePrevious --> ProcessSubTerm[🔧 Process Previous Sub-terms<br/>if any exist]
    ProcessSubTerm --> ResetTracking[🔄 Reset All Tracking<br/>current_content = []<br/>sub_terms = []<br/>subterm = None]
    
    ResetTracking --> ParseMainTerm[🔍 Parse Main Term<br/>Extract: term + sense number<br/>e.g., "kena 1." → "kena" + "1."]
    ParseMainTerm --> InitContent[🎯 Initialize Content<br/>current_content = ["1. "]]
    InitContent --> NextSpan[➡️ Next Text Span]
    
    %% Content Type Classification
    ContentType -->|Sub-term Position<br/>126 ≤ x ≤ 127 + Bold| SubTermCheck{🔍 Numbered Sense?<br/>Pattern: ^\d+\.$}
    ContentType -->|Regular Content| RegularContent[📝 Accumulate Content<br/>current_content.append()]
    ContentType -->|Sub-term Content| SubTermContent[📝 Accumulate Sub-term<br/>sub_terms_def.append()]
    
    %% Sub-term Processing
    SubTermCheck -->|Yes + Has Current Sub-term| AddToSubTerm[✅ Add to Current Sub-term<br/>sub_terms_def.append("4. ")]
    SubTermCheck -->|No or New Sub-term| ProcessPrevSubTerm[💾 Process Previous Sub-term]
    
    ProcessPrevSubTerm --> ParseSubTerm[🔍 Parse Sub-term<br/>Check for sense numbers<br/>e.g., "mengena 1."]
    ParseSubTerm --> CreateSubTerm[🆕 Create New Sub-term<br/>subterm = "mengena"<br/>sub_terms_def = ["1. "]]
    
    AddToSubTerm --> NextSpan
    CreateSubTerm --> NextSpan
    RegularContent --> NextSpan
    SubTermContent --> NextSpan
    
    %% Content Processing & Optimization
    NextSpan --> MoreSpans{📄 More Text Spans?}
    MoreSpans -->|Yes| ExtractText
    MoreSpans -->|No| FinalEntry[🏁 Process Final Entry]
    
    FinalEntry --> OptimizedProcessing[⚡ Optimized Content Processing<br/>Ultra-fast metadata extraction<br/>Batch processing]
    
    OptimizedProcessing --> SplitSenses[🔢 Split by Numbered Senses<br/>Using Metadata Analysis]
    
    %% Split by Numbered Senses (Critical Fix)
    SplitSenses --> MetadataSearch[🔍 Search All Metadata<br/>Find bold numbered patterns<br/>"1.", "2.", "3.", etc.]
    MetadataSearch --> PatternMatch[🎯 Pattern Matching<br/>Multiple search patterns:<br/>• "2."<br/>• "2 ."<br/>• "2. " (with space)]
    PatternMatch --> PositionSort[📊 Sort by Position<br/>Ensure correct order]
    PositionSort --> ContentSplit[✂️ Split Content<br/>Create sense sections<br/>Each with metadata]
    
    ContentSplit --> MergeResults[🔄 Merge Chunk Results]
    MergeResults --> SaveExtracted[💾 Save Extracted Data<br/>extracted_entries.json<br/>extraction_metadata.json]
    
    %% PARSING PHASE
    SaveExtracted --> ParsePhase{🧠 Parse Phase?<br/>Not extract-only}
    ParsePhase -->|Yes| LoadExtracted[📖 Load Extracted Data]
    ParsePhase -->|No| ExtractionComplete[✅ Extraction Complete]
    
    LoadExtracted --> ClassifySentences[🏷️ Classify Sentences<br/>Main Definition<br/>Sample Term<br/>Sample Sentence]
    
    %% Sentence Classification Logic
    ClassifySentences --> ItalicCheck{💭 Italic Text?}
    ItalicCheck -->|Yes| TildeCheck{🌊 Contains Tilde ~?}
    ItalicCheck -->|No| MainDef[🎯 Main Definition]
    
    TildeCheck -->|Yes| EqualsCheck{🟰 Contains = nearby?<br/>Within 2 characters}
    TildeCheck -->|No| SampleSent[💬 Sample Sentence]
    
    EqualsCheck -->|Yes| IncludeEquals[✅ Include = in Sample Term<br/>~ apa = apa ~]
    EqualsCheck -->|No| SampleTerm[🏷️ Sample Term]
    
    IncludeEquals --> SampleTerm
    SampleTerm --> GroupLettered[🔤 Group Lettered Definitions<br/>a), b), c) → Single definition]
    
    MainDef --> GroupLettered
    SampleSent --> GroupLettered
    
    %% Split Definition by Numbered Senses (Parsing Fix)
    GroupLettered --> SplitDefSenses[🔢 Split Definition by Senses<br/>Find bold numbered patterns<br/>Create separate definitions]
    SplitDefSenses --> ValidateMetadata[✅ Validate with Metadata<br/>Ensure bold numbers exist]
    ValidateMetadata --> SaveParsed[💾 Save Parsed Data<br/>parsed_data.json]
    
    %% RESTRUCTURING PHASE
    SaveParsed --> RestructurePhase{🏗️ Restructure Phase?<br/>Not parse-only}
    RestructurePhase -->|Yes| LoadParsed[📖 Load Parsed Data]
    RestructurePhase -->|No| ParsingComplete[✅ Parsing Complete]
    
    LoadParsed --> FormatJSON[📋 Format to Final JSON<br/>Standardize structure<br/>Clean data]
    FormatJSON --> OrganizeSenses[🗂️ Organize Senses<br/>Group by definition numbers<br/>Separate sub-terms]
    OrganizeSenses --> SaveFinal[💾 Save Final Dictionary<br/>final_dictionary.json]
    
    %% Completion Paths
    SaveFinal --> LetterComplete{🔤 Letter Complete?<br/>More letters to process}
    LetterComplete -->|Yes, More Letters| LetterLoop
    LetterComplete -->|No, All Done| FinalComplete[🎉 Pipeline Complete!]
    
    ExtractionComplete --> CheckMode{🔍 Check Mode}
    ParsingComplete --> CheckMode
    CheckMode -->|Letter Mode| LetterComplete
    CheckMode -->|Custom Range| FinalComplete
    
    FinalComplete --> Stats[📊 Display Statistics<br/>• Total time<br/>• Entries processed<br/>• Success rate<br/>• Output files]
    Stats --> End([🏁 End])
    
    %% Styling
    classDef extractionPhase fill:#e1f5fe,stroke:#01579b,stroke-width:2px
    classDef parsingPhase fill:#f3e5f5,stroke:#4a148c,stroke-width:2px
    classDef restructurePhase fill:#e8f5e8,stroke:#1b5e20,stroke-width:2px
    classDef criticalFix fill:#ffebee,stroke:#c62828,stroke-width:3px
    classDef decision fill:#fff3e0,stroke:#e65100,stroke-width:2px
    
    class ChunkSplit,ParallelExtract,ExtractText,MainTermCheck,SavePrevious,ProcessSubTerm,SplitSenses,MetadataSearch,PatternMatch,PositionSort,ContentSplit,MergeResults,SaveExtracted extractionPhase
    class ClassifySentences,ItalicCheck,TildeCheck,EqualsCheck,SampleTerm,GroupLettered,SplitDefSenses,ValidateMetadata,SaveParsed parsingPhase
    class FormatJSON,OrganizeSenses,SaveFinal restructurePhase
    class SplitSenses,MetadataSearch,SplitDefSenses,SubTermCheck criticalFix
    class FullMode,ExtractOnly,MainTermCheck,ContentType,SubTermCheck,ItalicCheck,TildeCheck,EqualsCheck,ParsePhase,RestructurePhase decision
```

## 🔧 Critical Bug Fixes Highlighted

### ✅ Fix 1: Split by Numbered Senses (Extraction)
- **Problem**: Only detecting sense "1", missing senses 2-7
- **Solution**: Enhanced metadata scanning with multiple search patterns
- **Impact**: All 7 senses now correctly detected and separated

### ✅ Fix 2: Sub-term Numbered Sense Handling
- **Problem**: "4." treated as new sub-term instead of sense within "mengenakan"
- **Solution**: Added numbered sense pattern detection in sub-term logic
- **Impact**: Correct sub-term structure with multiple senses

### ✅ Fix 3: Sample Term Equals Sign Inclusion
- **Problem**: "=" not included in sample terms like "~ apa = apa ~"
- **Solution**: Enhanced tilde proximity detection to include nearby "="
- **Impact**: Complete sample term capture

### ✅ Fix 4: Lettered Sub-definition Grouping
- **Problem**: a), b), c) treated as separate sentences
- **Solution**: Post-classification grouping of consecutive lettered definitions
- **Impact**: Proper definition structure

## 📊 Performance Optimizations

1. **Parallel Processing**: 8 CPU cores for extraction
2. **Chunk Boundaries**: Safe splitting to avoid entry corruption
3. **Batch Metadata**: Optimized metadata processing
4. **Memory Management**: Efficient data structures
5. **Fast Regex**: Pre-compiled patterns for speed

## 🎯 Output Structure

```
Final_Output/
├── extracted_entries/
│   ├── entries_a.json (Letter A entries)
│   ├── entries_b.json (Letter B entries)
│   └── ...
├── extraction_metadata/
│   ├── metadata_a.json
│   └── ...
├── parsed_data/
│   ├── parsed_a.json
│   └── ...
└── final_entries/
    ├── final_a.json
    └── ...
```

## 🚀 Usage Commands

1. **Full Pipeline (All Letters)**: `python dictionary_pipeline.py --full --output-dir "Complete_Dictionary"`
2. **Single Letter**: `python dictionary_pipeline.py --start 2 --end 255 --output-dir "Letter_A"`
3. **Extraction Only**: `python dictionary_pipeline.py --full --extract-only --output-dir "Extraction_Only"`

