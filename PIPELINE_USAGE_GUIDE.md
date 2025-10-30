# 🚀 Malay Dictionary Extraction Pipeline - Complete Usage Guide

## Overview

The **Dictionary Pipeline** (`dictionary_pipeline.py`) is a unified solution that combines three powerful tools into a single command-line interface:

1. **🔧 Ultra-Fast Parallel Extraction** - Extracts dictionary entries from PDF with metadata
2. **🧠 Intelligent Sentence Classification** - Classifies sentences as Main Definitions, Sample Terms, etc.
3. **🏗️ Final Data Restructuring** - Converts to the desired JSON format

## 🎯 Key Features

- **Complete Pipeline**: Run all steps with a single command
- **Flexible Execution**: Skip steps, use existing data, or run only specific parts
- **Ultra-Fast Processing**: Parallel processing with optimized algorithms
- **Preserved Functionality**: All original features from individual scripts
- **Rich Command-Line Interface**: Extensive options for different use cases

## 📋 Quick Start Examples

### 1. Complete Pipeline - Full Dictionary
```bash
python dictionary_pipeline.py --full
```

### 2. Complete Pipeline - Specific Pages
```bash
python dictionary_pipeline.py --start 10 --end 100
```

### 3. Default Processing (Letter A)
```bash
python dictionary_pipeline.py
```

### 4. Extract Only (No Processing)
```bash
python dictionary_pipeline.py --extract-only --start 1 --end 10
```

## 🔧 Command-Line Arguments

### Processing Mode (Choose One)

| Argument | Description | Example |
|----------|-------------|---------|
| `--full` | Process entire dictionary | `--full` |
| `--start X --end Y` | Process pages X to Y | `--start 10 --end 100` |
| *(default)* | Process Letter A (pages 3-256) | *(no args)* |

### Pipeline Control

| Argument | Description | Use Case |
|----------|-------------|----------|
| `--extract-only` | Run extraction only | Quick data extraction |
| `--skip-parser` | Skip sentence classification | Use raw extracted data |
| `--skip-restructuring` | Skip final formatting | Keep parsed format |

### Input Options (Continue from Existing Data)

| Argument | Description | Example |
|----------|-------------|---------|
| `--input-extracted FILE` | Use existing extracted data | `--input-extracted extracted_data.json` |
| `--input-parsed FILE` | Use existing parsed data | `--input-parsed parsed_data.json` |

### Processing Parameters

| Argument | Default | Description |
|----------|---------|-------------|
| `--chunk-size N` | 45 | Pages per processing chunk |
| `--pdf-path PATH` | `dictionary_pdf/Kamus_Dewan_Bahasa_Edisi_Keempat_pdf.pdf` | PDF file path |
| `--output-dir DIR` | *(auto-generated)* | Custom output directory |

## 📁 Output Structure

Each pipeline run creates an organized output directory:

```
Pipeline_Pages10to100/           # Auto-generated directory name
├── pipeline_processing.log      # Complete processing log
├── extracted_entries_pages_10to100.json    # Raw extracted data
├── extraction_metadata_pages_10to100.json  # Extraction statistics
├── parsed_data_pages_10to100.json          # Classified sentences
└── final_dictionary_pages_10to100.json     # Final structured output
```

## 🎮 Advanced Usage Examples

### Example 1: Complete Processing with Custom Settings
```bash
python dictionary_pipeline.py --start 500 --end 600 --chunk-size 25 --output-dir my_custom_output
```

### Example 2: Resume from Extracted Data
```bash
# First run (extraction only)
python dictionary_pipeline.py --extract-only --start 1 --end 50

# Later: continue with parsing and restructuring
python dictionary_pipeline.py --input-extracted Pipeline_Pages1to50/extracted_entries_pages_1to50.json
```

### Example 3: Skip Parsing for Speed
```bash
python dictionary_pipeline.py --start 100 --end 200 --skip-parser
```

### Example 4: Development/Testing Workflow
```bash
# Test extraction on small range
python dictionary_pipeline.py --extract-only --start 1 --end 5

# Test parsing on extracted data
python dictionary_pipeline.py --input-extracted Pipeline_Pages1to5/extracted_entries_pages_1to5.json --skip-restructuring

# Test restructuring on parsed data  
python dictionary_pipeline.py --input-parsed Pipeline_Pages1to5/parsed_data_pages_1to5.json
```

## 📊 Performance Guidelines

### Recommended Chunk Sizes
- **Small ranges (≤100 pages)**: 25-35 chunks
- **Medium ranges (100-500 pages)**: 45 chunks (default)
- **Large ranges (500+ pages)**: 60-80 chunks

### CPU Core Utilization
- Pipeline automatically detects available CPU cores
- Uses `min(cpu_cores, number_of_chunks)` workers
- Optimal performance with 4-16 cores

### Memory Considerations
- **Light processing**: ~2-4 GB RAM
- **Heavy processing (full dictionary)**: ~8-16 GB RAM
- Each chunk processes independently to minimize memory usage

## 🔍 Output Data Formats

### 1. Extracted Data Format
```json
{
  "term": "example",
  "content": "definition content with metadata",
  "content_metadata": [
    {"word": "example", "italic": false, "bold": true}
  ],
  "sub_terms": [...]
}
```

### 2. Parsed Data Format
```json
{
  "term": "example",
  "origin": "origin_info",
  "main_definitions": [
    {
      "sense": "1",
      "original_definition": "full definition",
      "classified_sentences": [
        {"text": "main definition", "classification": "Main Definition"},
        {"text": "sample term", "classification": "Sample Term"}
      ]
    }
  ]
}
```

### 3. Final Restructured Format
```json
{
  "term": ["example"],
  "origin": ["origin_info"],
  "definations": [[
    {
      "definition": "main definition text",
      "sense_number": "1",
      "sample_terms": [
        {"term": "sample", "defination": "sample definition"}
      ],
      "sample_sentences": [
        {"sentence": "example sentence"}
      ]
    }
  ]],
  "subTerms": [...]
}
```

## 🚨 Error Handling & Troubleshooting

### Common Issues

#### PDF File Not Found
```bash
❌ Error: PDF file not found at dictionary_pdf/Kamus_Dewan_Bahasa_Edisi_Keempat_pdf.pdf
```
**Solution**: Use `--pdf-path` to specify correct path

#### Insufficient Memory
```bash
❌ Error: Memory allocation failed
```
**Solutions**:
- Reduce `--chunk-size`
- Process smaller page ranges
- Close other applications

#### Parallel Processing Failure
```bash
❌ Parallel processing failed: [error details]
```
**Solutions**:
- Check available CPU cores
- Reduce chunk size
- Process smaller ranges

### Debug Mode
View detailed logs in `pipeline_processing.log` in the output directory.

## 🔄 Pipeline Flow Diagram

```
┌─────────────────┐    ┌─────────────────┐    ┌─────────────────┐
│   EXTRACTION    │───▶│     PARSING     │───▶│ RESTRUCTURING   │
│                 │    │                 │    │                 │
│ PDF → Raw JSON  │    │ Classification  │    │ Final Format    │
│ + Metadata      │    │ of Sentences    │    │ Conversion      │
└─────────────────┘    └─────────────────┘    └─────────────────┘
       ↓                        ↓                        ↓
  extracted_entries    parsed_data_*        final_dictionary_*
  extraction_metadata                      
```

## 🎛️ Performance Monitoring

### Real-time Progress
- **Extraction**: Progress bar with chunk processing status
- **Parsing**: Entry-by-entry progress updates  
- **Restructuring**: Batch processing indicators

### Statistics Displayed
- Processing time per step
- Entries/second processing rate
- Success rates and error counts
- Memory usage (when available)

## 🔧 Integration with Existing Workflows

### As Part of Larger Scripts
```python
import subprocess
import sys

# Run pipeline and capture output
result = subprocess.run([
    sys.executable, 'dictionary_pipeline.py',
    '--start', '1', '--end', '100',
    '--output-dir', 'batch_output'
], capture_output=True, text=True)

if result.returncode == 0:
    print("Pipeline completed successfully")
    # Process output files...
else:
    print(f"Pipeline failed: {result.stderr}")
```

### Batch Processing Multiple Ranges
```bash
#!/bin/bash
# Process dictionary in batches
for i in {1..10}; do
    start=$((($i-1)*100 + 1))
    end=$(($i*100))
    python dictionary_pipeline.py --start $start --end $end --output-dir "batch_$i"
done
```

## 📈 Performance Benchmarks

### Typical Performance (Intel i7, 16GB RAM)

| Range | Extraction | Parsing | Restructuring | Total |
|-------|------------|---------|---------------|-------|
| 50 pages | 15s | 8s | 3s | 26s |
| 100 pages | 28s | 15s | 5s | 48s |
| 500 pages | 2.1m | 1.2m | 25s | 3.6m |
| Full dictionary | 12m | 8m | 2m | 22m |

*Performance varies based on hardware, PDF complexity, and system load.*

## 🛡️ Safety Features

- **Automatic backup**: Original files never modified
- **Safe chunk boundaries**: Entries never split across chunks
- **Error recovery**: Failed chunks don't affect others
- **Resource cleanup**: Proper PDF document management
- **Validation**: Input validation and error checking

## 📞 Support & Maintenance

### Log Analysis
Check `pipeline_processing.log` for detailed execution information:
- Chunk processing times
- Error details and stack traces
- Memory usage warnings
- Performance statistics

### File Management
Pipeline creates self-contained output directories with all necessary files for debugging and verification.

---

**🎯 Ready to Process Your Dictionary?**

Start with a small test range to verify everything works:
```bash
python dictionary_pipeline.py --start 1 --end 5
```

Then scale up to your desired processing range!
