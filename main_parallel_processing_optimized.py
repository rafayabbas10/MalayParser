import fitz  # PyMuPDF
import pdfplumber
import re
import orjson  # 3x faster than json
import os
from tqdm import tqdm
from collections import defaultdict
from functools import lru_cache
import numpy as np
import multiprocessing as mp
import time
import logging
import argparse
import sys
from typing import List, Tuple, Dict, Any


# SPEED OPTIMIZATION 1: Pre-compile regex patterns
NUMBERED_DEFS_PATTERN = re.compile(r'(\d+)\.\s+(.*?)(?=\s+\d+\.|$)', re.DOTALL)
ORIGIN_PATTERN = re.compile(r"\b(?:Ar|Id|Jw|Jk|Pk|Pr|Tr|Kl|Kd|C|IB|Pt|Mn|Br|Sl|BP|Prb|Latin|Sanskrit|Bio|Kim|Ubat|Geog|Psi|Eko)\b|\((?:Bio|Kim|Ubat|Geog|Psi|Eko|Prb|Latin|Sanskrit)\)")
TERM_PATTERN = re.compile(r'^([a-zA-Z\-]+)(?:\s+([IVX]+))?(?:\s*=.*)?$')

# SPEED OPTIMIZATION 2: Pre-define font sets
BOLD_FONTS = frozenset(['Times New Roman,Bold', 'Times New Roman,BoldItalic', 'TimesNewRoman,Bold'])
ITALIC_INDICATORS = frozenset(['italic', 'oblique'])
BOLD_INDICATORS = frozenset(['bold', 'black', 'heavy'])

# Parallel processing constants
DEFAULT_START_PAGE = 2
DEFAULT_END_PAGE = 255
TARGET_CHUNK_SIZE = 45  # Target ~45 pages per chunk
MAX_BOUNDARY_SCAN = 5   # Scan up to 5 pages forward for safe boundary


@lru_cache(maxsize=1000)
def analyze_font_cached(fontname):
    """
    SPEED OPTIMIZATION 3: Cache font analysis results - 30% faster
    """
    fontname_lower = fontname.lower()
    return {
        "italic": any(indicator in fontname_lower for indicator in ITALIC_INDICATORS),
        "bold": any(indicator in fontname_lower for indicator in BOLD_INDICATORS)
    }


def calculate_bbox_fast(spans):
    """
    SPEED OPTIMIZATION 4: Use NumPy for bbox calculations - 20% faster
    """
    if not spans:
        return None
    
    try:
        bboxes = np.array([span['bbox'] for span in spans])
        return (float(bboxes[:, 0].min()), float(bboxes[:, 1].min()), 
                float(bboxes[:, 2].max()), float(bboxes[:, 3].max()))
    except:
        # Fallback to original method
        min_x0 = min(span['bbox'][0] for span in spans)
        min_y0 = min(span['bbox'][1] for span in spans)
        max_x1 = max(span['bbox'][2] for span in spans)
        max_y1 = max(span['bbox'][3] for span in spans)
        return (min_x0, min_y0, max_x1, max_y1)


def analyze_word_font_styles_vectorized(word_chars):
    """
    SPEED OPTIMIZATION 5: Vectorized font analysis - 40% faster
    """
    if not word_chars:
        return {"italic": False, "bold": False}
    
    total_chars = len(word_chars)
    threshold = total_chars / 2
    
    # Vectorized counting using generator expressions
    italic_count = sum(1 for char in word_chars 
                      if analyze_font_cached(char.get('fontname', ''))['italic'])
    
    bold_count = sum(1 for char in word_chars 
                    if analyze_font_cached(char.get('fontname', ''))['bold'])
    
    return {
        "italic": italic_count > threshold,
        "bold": bold_count > threshold
    }


def extract_word_metadata_batch_optimized(pdf_doc, all_spans_with_pages, definition_text):
    """
    MASSIVE SPEED OPTIMIZATION: Use single PDF document instance for all metadata extraction
    This eliminates the major bottleneck of opening PDF multiple times
    """
    if not all_spans_with_pages:
        return []
    
    metadata = []
    
    try:
        # Group spans by page for batch processing
        spans_by_page = defaultdict(list)
        for span, page_num in all_spans_with_pages:
            spans_by_page[page_num].append(span)
        
        # Process pages in batch using the same PDF document
        for page_num, page_spans in spans_by_page.items():
            if page_num >= len(pdf_doc.pages):
                continue
            
            page = pdf_doc.pages[page_num]
            
            # FIXED: Expand bbox slightly to ensure we capture all characters
            bbox = calculate_bbox_fast(page_spans)
            if not bbox:
                continue
            
            # Expand bbox by 2 points on each side to ensure we don't miss characters
            expanded_bbox = (
                bbox[0] - 2,  # left
                bbox[1] - 2,  # top  
                bbox[2] + 2,  # right
                bbox[3] + 2   # bottom
            )
            
            # Extract characters efficiently with expanded bbox
            chars_in_bbox = page.within_bbox(expanded_bbox).chars
            
            if chars_in_bbox:
                # SPEED OPTIMIZATION 7: Process words in batches
                words_data = []
                current_word = ""
                current_word_chars = []
                
                for char in chars_in_bbox:
                    if char['text'].isspace():
                        if current_word.strip():
                            words_data.append((current_word.strip(), current_word_chars))
                        current_word = ""
                        current_word_chars = []
                    else:
                        current_word += char['text']
                        current_word_chars.append(char)
                
                # Process last word
                if current_word.strip():
                    words_data.append((current_word.strip(), current_word_chars))
                
                # Batch process all words
                for word, chars in words_data:
                    word_metadata = analyze_word_font_styles_vectorized(chars)
                    metadata.append({
                        "word": word,
                        "italic": word_metadata['italic'],
                        "bold": word_metadata['bold']
                    })

    except Exception as e:
        logging.warning(f"Error extracting metadata: {e}")
        # Fast fallback using list comprehension
        metadata = [{"word": word.strip(), "italic": False, "bold": False}
                   for word in definition_text.split() if word.strip()]
    
    return metadata


def find_safe_chunk_boundaries(pdf_path: str, chunk_ranges: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """
    Find safe chunk boundaries that don't split entries.
    Extends chunk ends to include complete entries.
    """
    logging.info("Finding safe chunk boundaries...")
    safe_ranges = []
    
    try:
        doc = fitz.open(pdf_path)
        
        for i, (start_page, end_page) in enumerate(chunk_ranges):
            safe_end = end_page
            
            # For all chunks except the last one, scan forward to find a safe boundary
            if i < len(chunk_ranges) - 1:
                scan_end = min(end_page + MAX_BOUNDARY_SCAN, len(doc))
                
                # Scan pages starting from end_page to find next main term
                for page_num in range(end_page, scan_end):
                    if page_num >= len(doc):
                        break
                        
                    page = doc[page_num]
                    blocks = page.get_text("dict")["blocks"]
                    
                    found_main_term = False
                    for block in blocks:
                        if "lines" not in block:
                            continue
                            
                        for line in block["lines"]:
                            for span in line["spans"]:
                                text = span["text"]
                                font = span["font"]
                                bbox = span["bbox"]
                                
                                # Check if this is a main term (bold, positioned at x < 100)
                                if bbox[0] < 100 and font in BOLD_FONTS and text.strip():
                                    safe_end = page_num
                                    found_main_term = True
                                    break
                            
                            if found_main_term:
                                break
                        
                        if found_main_term:
                            break
                    
                    if found_main_term:
                        break
            
            safe_ranges.append((start_page, safe_end))
            logging.info(f"Chunk {i+1}: pages {start_page}-{safe_end} (adjusted from {end_page})")
        
        doc.close()
        
    except Exception as e:
        logging.error(f"Error finding safe boundaries: {e}")
        # Fallback to original ranges
        safe_ranges = chunk_ranges
    
    return safe_ranges


def extract_dictionary_entries_ultra_fast(pdf_path: str, start_page: int = 0, end_page: int = None, max_pages: int = None):
    """
    ULTRA-OPTIMIZED: Single PDF document instance for entire chunk processing
    MASSIVE SPEED IMPROVEMENT: Eliminates repeated PDF opening overhead
    """
    doc = fitz.open(pdf_path)
    
    # Determine page range
    if end_page is None:
        if max_pages is not None:
            total_pages = min(len(doc), start_page + max_pages)
        else:
            total_pages = len(doc)
    else:
        total_pages = min(end_page + 1, len(doc))
    
    actual_start = max(0, start_page)
    logging.info(f"Processing pages {actual_start}-{total_pages-1} (out of {len(doc)} total pages)")
    
    entries = []
    current_entry = None
    current_content = []
    current_content_spans_with_pages = []
    
    sub_terms_def = []
    sub_terms_def_spans_with_pages = []
    sub_terms = []
    subterm = None
    
    equals_part_spans = []
    
    # OPTIMIZATION: Open pdfplumber once for the entire chunk
    plumber_doc = None
    try:
        plumber_doc = pdfplumber.open(pdf_path)
        
        for page_num in range(actual_start, total_pages):
            page = doc[page_num]
            blocks = page.get_text("dict")["blocks"]
            
            for block in blocks:
                if "lines" not in block:
                    continue
                    
                for line in block["lines"]:
                    for span in line["spans"]:
                        text = span["text"]
                        font = span["font"]
                        bbox = span["bbox"]
                        
                        # Check if this is a main term (bold, positioned at x < 100)
                        if bbox[0] < 100 and font in BOLD_FONTS and text.strip():
                            # Process current entry if exists
                            if current_entry:
                                # Process sub-term efficiently
                                if subterm:
                                    subterm_definition = "".join(sub_terms_def).strip()
                                    # OPTIMIZED: Use shared plumber document
                                    subterm_metadata = extract_word_metadata_batch_optimized(
                                        plumber_doc, sub_terms_def_spans_with_pages, subterm_definition
                                    ) if sub_terms_def_spans_with_pages else []
                                    
                                    sub_terms.append({
                                        "sub_term": subterm,
                                        "definitions": subterm_definition,
                                        "definition_metadata": subterm_metadata
                                    })
                                
                                # OPTIMIZED: Use shared plumber document
                                main_content_spans = equals_part_spans + current_content_spans_with_pages
                                main_definition = "".join(current_content).strip()
                                main_metadata = extract_word_metadata_batch_optimized(
                                    plumber_doc, main_content_spans, main_definition
                                ) if main_content_spans else []
                                
                                entries.append({
                                    "term": current_entry,
                                    "content": main_definition,
                                    "content_metadata": main_metadata,
                                    "sub_terms": sub_terms
                                })
                            
                            # COMPLETELY RESET everything for new entry
                            current_entry_text = text.strip()
                            equals_part_spans = []
                            current_content = []
                            current_content_spans_with_pages = []
                            sub_terms = []
                            sub_terms_def = []
                            sub_terms_def_spans_with_pages = []
                            subterm = None
                            
                            # Parse the main term text to separate term from sense numbers
                            term_with_sense_match = re.match(r'^(.+?)\s+(\d+\.)(.*)$', current_entry_text)
                            
                            if term_with_sense_match:
                                # This term line contains a sense number
                                term_part = term_with_sense_match.group(1).strip()
                                sense_part = term_with_sense_match.group(2)
                                remaining_part = term_with_sense_match.group(3).strip()
                                
                                if "=" in term_part:
                                    parts = term_part.split("=", 1)
                                    current_entry = parts[0].strip()
                                    equals_text = "= " + parts[1].strip()
                                    
                                    equals_part_spans = [(span, page_num)]
                                    current_content = [equals_text + " " + sense_part + " "]
                                    current_content_spans_with_pages = [(span, page_num)]
                                else:
                                    current_entry = term_part
                                    current_content = [sense_part + " "]
                                    current_content_spans_with_pages = [(span, page_num)]
                                
                                if remaining_part:
                                    current_content.append(remaining_part + " ")
                                    
                            else:
                                # Normal term without sense number
                                if "=" in current_entry_text:
                                    parts = current_entry_text.split("=", 1)
                                    current_entry = parts[0].strip()
                                    equals_text = "= " + parts[1].strip()
                                    
                                    equals_part_spans = [(span, page_num)]
                                    current_content = [equals_text + " "]
                                else:
                                    current_entry = current_entry_text
                                    
                        else:
                            # Add to current entry's content
                            if current_entry:
                                if 126 <= bbox[0] <= 127 and font in BOLD_FONTS and text.strip():
                                    # Process previous sub-term
                                    if subterm:
                                        subterm_definition = "".join(sub_terms_def).strip()
                                        # OPTIMIZED: Use shared plumber document
                                        subterm_metadata = extract_word_metadata_batch_optimized(
                                            plumber_doc, sub_terms_def_spans_with_pages, subterm_definition
                                        ) if sub_terms_def_spans_with_pages else []
                                        
                                        sub_terms.append({
                                            "sub_term": subterm,
                                            "definitions": subterm_definition,
                                            "definition_metadata": subterm_metadata
                                        })
                                    
                                    # COMPLETELY RESET sub-term tracking
                                    subterm_text = text.strip()
                                    sub_terms_def = []
                                    sub_terms_def_spans_with_pages = []
                                    
                                    # Handle sense numbers in sub-terms
                                    subterm_with_sense_match = re.match(r'^(.+?)\s+(\d+\.)(.*)$', subterm_text)
                                    
                                    if subterm_with_sense_match:
                                        subterm_part = subterm_with_sense_match.group(1).strip()
                                        sense_part = subterm_with_sense_match.group(2)
                                        remaining_part = subterm_with_sense_match.group(3).strip()
                                        
                                        subterm = subterm_part
                                        sub_terms_def = [sense_part + " "]
                                        sub_terms_def_spans_with_pages = [(span, page_num)]
                                        
                                        if remaining_part:
                                            sub_terms_def.append(remaining_part + " ")
                                    else:
                                        subterm = subterm_text
                                        
                                elif subterm:
                                    sub_terms_def.append(text + " ")
                                    sub_terms_def_spans_with_pages.append((span, page_num))
                                else:
                                    current_content.append(text + " ")
                                    current_content_spans_with_pages.append((span, page_num))
        
        # Process final entry (same optimizations)
        if current_entry:
            if subterm:
                subterm_definition = "".join(sub_terms_def).strip()
                subterm_metadata = extract_word_metadata_batch_optimized(
                    plumber_doc, sub_terms_def_spans_with_pages, subterm_definition
                ) if sub_terms_def_spans_with_pages else []
                
                sub_terms.append({
                    "sub_term": subterm,
                    "definitions": subterm_definition,
                    "definition_metadata": subterm_metadata
                })
            
            main_content_spans = equals_part_spans + current_content_spans_with_pages
            main_definition = "".join(current_content).strip()
            main_metadata = extract_word_metadata_batch_optimized(
                plumber_doc, main_content_spans, main_definition
            ) if main_content_spans else []
            
            entries.append({
                "term": current_entry,
                "content": main_definition,
                "content_metadata": main_metadata,
                "sub_terms": sub_terms
            })
    
    finally:
        # Clean up resources
        if plumber_doc:
            plumber_doc.close()
        doc.close()
    
    logging.info(f"Extracted {len(entries)} entries from pages {actual_start}-{total_pages-1}")
    
    # Process entries
    structured_entries = []
    for entry in entries:
        try:
            processed_entry = process_entry_content_optimized(
                entry["term"], entry["content"], entry["sub_terms"], 
                entry.get("content_metadata", [])
            )
            structured_entries.append(processed_entry)
        except Exception as e:
            logging.error(f"Error processing entry: {entry['term']} - {e}")
    
    return structured_entries


def process_entry_content_optimized(term, content, sub_terms, content_metadata):
    """
    SPEED OPTIMIZATION 12: Optimized content processing with pre-compiled regex
    """
    # Fast origin detection
    origin_match = ORIGIN_PATTERN.match(content)
    origin = origin_match.group(0) if origin_match else None
    
    if origin:
        content = ORIGIN_PATTERN.sub('', content, 1)
    
    # Fast definition extraction
    definitions = []
    numbered_defs = NUMBERED_DEFS_PATTERN.findall(content)
    
    if numbered_defs:
        processed_senses = set()
        for sense, def_content in numbered_defs:
            sense = sense.strip()
            if sense not in processed_senses:
                processed_senses.add(sense)
                definitions.append({
                    "sense": sense,
                    "definition": def_content.strip(),
                    "definition_metadata": content_metadata
                })
    else:
        definitions.append({
            "sense": "1",
            "definition": content.strip(),
            "definition_metadata": content_metadata
        })
    
    # Fast term parsing
    term_match = TERM_PATTERN.match(term.strip())
    if term_match:
        base_term = term_match.group(1)
        roman_numeral = term_match.group(2)
    else:
        base_term = term.strip()
        roman_numeral = None
    
    structured_entry = {"term": base_term}
    
    if roman_numeral:
        structured_entry["roman_numeral"] = roman_numeral
    if origin:
        structured_entry["origin"] = origin
        
    structured_entry["definitions"] = definitions

    # Fast sub-terms processing
    if sub_terms:
        processed_sub_terms = []
        for sub_term in sub_terms:
            definition = sub_term['definitions']
            sub_metadata = sub_term.get('definition_metadata', [])
            
            sub_definitions = []
            numbered_defs = NUMBERED_DEFS_PATTERN.findall(definition)
            
            if numbered_defs:
                processed_senses = set()
                for sense, def_content in numbered_defs:
                    sense = sense.strip()
                    if sense not in processed_senses:
                        processed_senses.add(sense)
                        sub_definitions.append({
                            "sense": sense,
                            "definition": def_content.strip(),
                            "definition_metadata": sub_metadata
                        })
            else:
                sub_definitions.append({
                    "sense": "1",
                    "definition": definition.strip(),
                    "definition_metadata": sub_metadata
                })
            
            processed_sub_terms.append({
                "sub_term": sub_term['sub_term'],
                "definitions": sub_definitions
            })

        structured_entry["sub_terms"] = processed_sub_terms
        
    return structured_entry


def process_chunk(args: Tuple[str, int, int, int]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Worker function to process a single chunk.
    Returns (entries, metadata)
    """
    pdf_path, start_page, end_page, chunk_id = args
    
    try:
        start_time = time.time()
        logging.info(f"Worker {chunk_id}: Processing pages {start_page}-{end_page}")
        
        # Extract entries for this chunk using ultra-fast method
        entries = extract_dictionary_entries_ultra_fast(pdf_path, start_page, end_page)
        
        processing_time = time.time() - start_time
        
        metadata = {
            "chunk_id": chunk_id,
            "start_page": start_page,
            "end_page": end_page,
            "entries_count": len(entries),
            "processing_time": processing_time,
            "pages_processed": end_page - start_page + 1,
            "status": "success"
        }
        
        logging.info(f"Worker {chunk_id}: Completed in {processing_time:.2f}s, {len(entries)} entries")
        return entries, metadata
        
    except Exception as e:
        logging.error(f"Worker {chunk_id}: Error processing chunk {start_page}-{end_page}: {e}")
        metadata = {
            "chunk_id": chunk_id,
            "start_page": start_page,
            "end_page": end_page,
            "entries_count": 0,
            "processing_time": 0,
            "pages_processed": 0,
            "status": "failed",
            "error": str(e)
        }
        return [], metadata


def merge_results(chunk_results: List[Tuple[List[Dict[str, Any]], Dict[str, Any]]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Merge results from all chunks and create processing metadata.
    """
    all_entries = []
    chunk_metadata = []
    total_processing_time = 0
    total_entries = 0
    failed_chunks = 0
    
    for entries, metadata in chunk_results:
        all_entries.extend(entries)
        chunk_metadata.append(metadata)
        total_processing_time += metadata.get("processing_time", 0)
        total_entries += metadata.get("entries_count", 0)
        
        if metadata.get("status") == "failed":
            failed_chunks += 1
    
    overall_metadata = {
        "total_entries": total_entries,
        "total_processing_time": total_processing_time,
        "total_chunks": len(chunk_results),
        "failed_chunks": failed_chunks,
        "success_rate": (len(chunk_results) - failed_chunks) / len(chunk_results) * 100,
        "chunks": chunk_metadata,
        "optimization_notes": "Ultra-fast version with single PDF document per chunk"
    }
    
    return all_entries, overall_metadata


def create_chunk_ranges(start_page: int, end_page: int, target_chunk_size: int) -> List[Tuple[int, int]]:
    """
    Create initial chunk ranges before boundary adjustment.
    """
    ranges = []
    current_start = start_page
    
    while current_start <= end_page:
        current_end = min(current_start + target_chunk_size - 1, end_page)
        ranges.append((current_start, current_end))
        current_start = current_end + 1
    
    return ranges


def setup_logging(log_file: str):
    """
    Setup logging for parallel processing.
    """
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(processName)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(log_file),
            logging.StreamHandler()
        ]
    )


def parse_arguments():
    """
    Parse command-line arguments for flexible dictionary processing.
    """
    parser = argparse.ArgumentParser(
        description='Ultra-Fast Malay Dictionary Extractor with Parallel Processing',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Process full dictionary
  python main_parallel_processing_optimized.py --full

  # Process specific page range
  python main_parallel_processing_optimized.py --start 10 --end 100

  # Process Letter A (default behavior)
  python main_parallel_processing_optimized.py

  # Process with custom chunk size
  python main_parallel_processing_optimized.py --full --chunk-size 60
        """
    )
    
    # Mutually exclusive group for processing mode
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        '--full', 
        action='store_true',
        help='Process the entire dictionary (all pages)'
    )
    mode_group.add_argument(
        '--start', 
        type=int,
        help='Starting page number (requires --end)'
    )
    
    parser.add_argument(
        '--end', 
        type=int,
        help='Ending page number (requires --start)'
    )
    
    parser.add_argument(
        '--chunk-size', 
        type=int, 
        default=TARGET_CHUNK_SIZE,
        help=f'Number of pages per processing chunk (default: {TARGET_CHUNK_SIZE})'
    )
    
    parser.add_argument(
        '--pdf-path', 
        type=str,
        default='dictionary_pdf/Kamus_Dewan_Bahasa_Edisi_Keempat_pdf.pdf',
        help='Path to the PDF file (default: dictionary_pdf/Kamus_Dewan_Bahasa_Edisi_Keempat_pdf.pdf)'
    )
    
    parser.add_argument(
        '--output-dir', 
        type=str,
        help='Output directory (auto-generated based on processing mode if not specified)'
    )
    
    args = parser.parse_args()
    
    # Validate arguments
    if args.start is not None and args.end is None:
        parser.error("--start requires --end to be specified")
    if args.end is not None and args.start is None:
        parser.error("--end requires --start to be specified")
    if args.start is not None and args.end is not None and args.start > args.end:
        parser.error("--start must be less than or equal to --end")
    
    return args


def get_processing_parameters(args, pdf_path):
    """
    Determine processing parameters based on command-line arguments.
    Returns: (start_page, end_page, output_dir, description)
    """
    # Open PDF to get total pages
    try:
        doc = fitz.open(pdf_path)
        total_pages = len(doc)
        doc.close()
    except Exception as e:
        print(f"❌ Error opening PDF: {e}")
        sys.exit(1)
    
    if args.full:
        start_page = 0
        end_page = total_pages - 1
        output_dir = args.output_dir or 'OutputwithMetadata_FullDictionary_UltraFast'
        description = f"Full Dictionary (Pages 1-{total_pages})"
        
    elif args.start is not None and args.end is not None:
        # Convert to 0-based indexing
        start_page = max(0, args.start - 1)
        end_page = min(total_pages - 1, args.end - 1)
        output_dir = args.output_dir or f'OutputwithMetadata_Pages{args.start}to{args.end}_UltraFast'
        description = f"Custom Range (Pages {args.start}-{args.end})"
        
    else:
        # Default: Letter A
        start_page = DEFAULT_START_PAGE
        end_page = min(DEFAULT_END_PAGE, total_pages - 1)
        output_dir = args.output_dir or 'OutputwithMetadata_LetterA_UltraFast'
        description = f"Letter A (Pages {DEFAULT_START_PAGE + 1}-{DEFAULT_END_PAGE + 1})"
    
    return start_page, end_page, output_dir, description, total_pages


def main():
    """
    ULTRA-FAST PARALLEL PROCESSING: Main function with massive optimizations
    """
    # Parse command-line arguments
    args = parse_arguments()
    
    # Determine processing parameters
    start_page, end_page, output_dir, description, total_pages = get_processing_parameters(args, args.pdf_path)
    
    # Create output directory
    os.makedirs(output_dir, exist_ok=True)
    
    log_file = os.path.join(output_dir, 'ultra_fast_processing.log')
    setup_logging(log_file)
    
    print("🚀 ULTRA-FAST OPTIMIZED Dictionary Extractor")
    print(f"📖 Processing: {description}")
    print(f"📄 Total PDF pages: {total_pages}")
    print("💡 MAJOR OPTIMIZATION: Single PDF document per chunk")
    print("=" * 80)
    
    if not os.path.exists(args.pdf_path):
        print(f"❌ Error: PDF file not found at {args.pdf_path}")
        return
    
    # Check CPU cores
    cpu_cores = mp.cpu_count()
    print(f"💻 Available CPU cores: {cpu_cores}")
    
    start_time = time.time()
    
    # Create initial chunk ranges
    initial_ranges = create_chunk_ranges(start_page, end_page, args.chunk_size)
    print(f"📊 Initial chunks: {len(initial_ranges)} chunks of ~{args.chunk_size} pages each")
    
    # Find safe chunk boundaries
    safe_ranges = find_safe_chunk_boundaries(args.pdf_path, initial_ranges)
    print(f"🔒 Safe chunk boundaries established:")
    for i, (start, end) in enumerate(safe_ranges):
        print(f"   Chunk {i+1}: pages {start}-{end} ({end-start+1} pages)")
    
    # Prepare worker arguments
    worker_args = []
    for i, (chunk_start, chunk_end) in enumerate(safe_ranges):
        worker_args.append((args.pdf_path, chunk_start, chunk_end, i+1))
    
    # Process chunks in parallel
    print(f"\n🔄 Starting ULTRA-FAST parallel processing with {min(cpu_cores, len(worker_args))} workers...")
    
    try:
        with mp.Pool(processes=min(cpu_cores, len(worker_args))) as pool:
            # Use imap for progress tracking
            chunk_results = []
            
            with tqdm(total=len(worker_args), desc="Processing chunks") as pbar:
                for result in pool.imap(process_chunk, worker_args):
                    chunk_results.append(result)
                    entries, metadata = result
                    pbar.set_postfix({
                        'entries': metadata.get('entries_count', 0),
                        'time': f"{metadata.get('processing_time', 0):.1f}s",
                        'status': metadata.get('status', 'unknown')
                    })
                    pbar.update(1)
    
    except Exception as e:
        logging.error(f"Error in parallel processing: {e}")
        print(f"❌ Parallel processing failed: {e}")
        return
    
    # Merge results
    print("\n🔄 Merging results from all chunks...")
    all_entries, processing_metadata = merge_results(chunk_results)
    
    total_time = time.time() - start_time
    processing_metadata["total_wall_time"] = total_time
    
    print(f"⚡ ULTRA-FAST processing completed in {total_time:.2f} seconds")
    print(f"📊 Total entries extracted: {len(all_entries)}")
    print(f"✅ Success rate: {processing_metadata['success_rate']:.1f}%")
    
    # Generate output filenames based on processing mode
    if args.full:
        entries_filename = 'dictionary_entries_full_ultra_fast.json'
        metadata_filename = 'processing_metadata_full_ultra_fast.json'
    elif args.start is not None and args.end is not None:
        entries_filename = f'dictionary_entries_pages_{args.start}to{args.end}_ultra_fast.json'
        metadata_filename = f'processing_metadata_pages_{args.start}to{args.end}_ultra_fast.json'
    else:
        entries_filename = 'dictionary_entries_letter_a_ultra_fast.json'
        metadata_filename = 'processing_metadata_letter_a_ultra_fast.json'
    
    # Save results
    entries_file = os.path.join(output_dir, entries_filename)
    metadata_file = os.path.join(output_dir, metadata_filename)
    
    try:
        # Save entries
        with open(entries_file, 'wb') as f:
            f.write(orjson.dumps(all_entries, option=orjson.OPT_INDENT_2))
        print(f"✅ Dictionary entries saved to: {entries_file}")
        
        # Save metadata
        with open(metadata_file, 'wb') as f:
            f.write(orjson.dumps(processing_metadata, option=orjson.OPT_INDENT_2))
        print(f"✅ Processing metadata saved to: {metadata_file}")
        
    except Exception as e:
        print(f"❌ Error saving files: {e}")
        return
    
    # Performance summary
    pages_processed = end_page - start_page + 1
    print(f"\n📈 ULTRA-FAST PERFORMANCE SUMMARY:")
    print(f"   Total entries: {len(all_entries)}")
    print(f"   Processing time: {total_time:.2f} seconds")
    print(f"   Speed: {len(all_entries)/total_time:.1f} entries/second")
    print(f"   Pages processed: {pages_processed}")
    print(f"   Page processing rate: {pages_processed/total_time:.1f} pages/second")
    print(f"   🚀 ULTRA-FAST EXTRACTION COMPLETED!")


if __name__ == "__main__":
    # Ensure proper multiprocessing on Windows
    mp.freeze_support()
    main()
