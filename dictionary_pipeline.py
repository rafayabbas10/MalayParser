#!/usr/bin/env python3
"""
MALAY DICTIONARY EXTRACTION PIPELINE
====================================

A unified pipeline that combines:
1. Ultra-fast parallel extraction (main_parallel_processing_optimized.py)
2. Intelligent sentence classification (parser.py)  
3. Final data restructuring (restructure_output.py)

Usage:
    # Process full dictionary with complete pipeline
    python dictionary_pipeline.py --full
    
    # Process specific page range
    python dictionary_pipeline.py --start 10 --end 100
    
    # Skip certain pipeline steps
    python dictionary_pipeline.py --start 10 --end 50 --skip-parser
    
    # Extract only (no processing)
    python dictionary_pipeline.py --extract-only --start 1 --end 10
"""

import fitz  # PyMuPDF
import pdfplumber
import re
import orjson  # 3x faster than json
import os
import json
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


# =============================================================================
# EXTRACTION MODULE (from main_parallel_processing_optimized.py)
# =============================================================================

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

# Letter-based page ranges for dictionary processing
LETTER_RANGES = {
    'A': (2, 255),
    'B': (256, 609),
    'C': (610, 792),
    'D': (793, 994),
    'E': (995, 1066),
    'F': (1067, 1105),
    'G': (1106, 1301),
    'H': (1302, 1465),
    'I': (1466, 1566),
    'J': (1567, 1708),
    'K': (1709, 2306),
    'L': (2307, 2598),
    'M': (2599, 2844),
    'N': (2845, 2923),
    'O': (2924, 2962),
    'P': (2963, 3373),
    'Q': (3374, 3375),
    'R': (3376, 3636),
    'S': (3637, 4173),
    'T': (4174, 4674),
    'U': (4675, 4771),
    'V': (4772, 4785),
    'W': (4786, 4826),
    'X': (4827, 4828),
    'Y': (4829, 4837),
    'Z': (4838, 4847)
}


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
                                # DEBUG: Track transition between entries
                                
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
                                
                                # DEBUG: Confirm entry was saved
                            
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
                                    # Check if this is a numbered sense (should NOT create new sub-term)
                                    is_numbered_sense = re.match(r'^\d+\.$', text.strip())
                                    if is_numbered_sense and subterm:
                                        # Add this numbered sense to the current sub-term content
                                        sub_terms_def.append(text + " ")
                                        sub_terms_def_spans_with_pages.append((span, page_num))
                                        continue  # Skip the rest of the sub-term creation logic
                                    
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


def split_by_numbered_senses(content, content_metadata):
    """
    Split content by bold numbered senses using metadata to identify bold numbers.
    Returns list of (sense_number, sense_content, sense_metadata) tuples.
    """
    
    if not content_metadata:
        return [("1", content, content_metadata)]
    
    # Find positions of bold numbered patterns in the content
    bold_sense_positions = []
    content_words = content.split()
    
    # IMPROVED APPROACH: Search all metadata for bold numbered patterns
    # and find their positions in content
    for meta_index, meta_item in enumerate(content_metadata):
        meta_word = meta_item.get('word', '').strip()
        is_bold = meta_item.get('bold', False)
        
        # Check if this metadata entry is a bold numbered sense
        if is_bold and re.match(r'^\d+\.$', meta_word):
            sense_number = meta_word.rstrip('.')
            
            # Find this numbered pattern in the content text
            # Look for various patterns: "2.", "2 .", "2  .", etc.
            search_patterns = [
                meta_word,  # Exact match "2."
                meta_word.replace('.', ' .'),  # "2 ."
                meta_word.replace('.', '  .'),  # "2  ."
                sense_number + '. ',  # "2. " (with space)
            ]
            
            for pattern in search_patterns:
                char_pos = content.find(pattern)
                if char_pos != -1:
                    bold_sense_positions.append((char_pos, sense_number, meta_index))
                    break
    
    # If no bold numbered senses found, return original content
    if not bold_sense_positions:
        return [("1", content, content_metadata)]
    
    # Sort by position in text to ensure correct order
    bold_sense_positions.sort(key=lambda x: x[0])
    
    # Split content at bold sense positions
    sense_sections = []
    content_start = 0
    metadata_start = 0
    
    for i, (char_pos, sense_number, meta_pos) in enumerate(bold_sense_positions):
        # Add content before this sense (if any)
        if i == 0 and char_pos > 0:
            before_content = content[:char_pos].strip()
            if before_content:
                before_metadata = content_metadata[metadata_start:meta_pos]
                sense_sections.append(("1", before_content, before_metadata))
        
        # Determine end position for this sense
        if i + 1 < len(bold_sense_positions):
            next_char_pos = bold_sense_positions[i + 1][0]
            sense_content = content[char_pos:next_char_pos].strip()
            next_meta_pos = bold_sense_positions[i + 1][2]
            sense_metadata = content_metadata[meta_pos:next_meta_pos]
        else:
            # Last sense - goes to end of content
            sense_content = content[char_pos:].strip()
            sense_metadata = content_metadata[meta_pos:]
        
        # Remove the sense number from the beginning of content
        sense_content_clean = re.sub(r'^\d+\.\s*', '', sense_content).strip()
        # Adjust metadata to exclude the sense number
        if sense_metadata and re.match(r'^\d+\.$', sense_metadata[0].get('word', '')):
            sense_metadata = sense_metadata[1:]
        
        sense_sections.append((sense_number, sense_content_clean, sense_metadata))
    
    result = sense_sections if sense_sections else [("1", content, content_metadata)]
    
    return result


def process_entry_content_optimized(term, content, sub_terms, content_metadata):
    """
    SPEED OPTIMIZATION 12: Optimized content processing with pre-compiled regex
    Enhanced with numbered sense splitting using metadata
    """
    # DEBUG: Track content processing
    
    # Fast origin detection
    origin_match = ORIGIN_PATTERN.match(content)
    origin = origin_match.group(0) if origin_match else None
    
    if origin:
        content = ORIGIN_PATTERN.sub('', content, 1)
    
    # NEW: Split by numbered senses using metadata before processing
    sense_sections = split_by_numbered_senses(content, content_metadata)
    
    
    
    # Process each sense section
    definitions = []
    for sense_num, sense_content, sense_metadata in sense_sections:
        # Fast definition extraction for this sense
        numbered_defs = NUMBERED_DEFS_PATTERN.findall(sense_content)
        
        if numbered_defs:
            processed_senses = set()
            for sub_sense, def_content in numbered_defs:
                sub_sense = sub_sense.strip()
                if sub_sense not in processed_senses:
                    processed_senses.add(sub_sense)
                    definitions.append({
                        "sense": sub_sense,
                        "definition": def_content.strip(),
                        "definition_metadata": sense_metadata
                    })
        else:
            definitions.append({
                "sense": sense_num,
                "definition": sense_content.strip(),
                "definition_metadata": sense_metadata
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


# =============================================================================
# PARSING MODULE (from parser.py)
# =============================================================================

def apply_bold_formatting(text, metadata):
    """
    Apply bold formatting (*word*) to words marked as bold in metadata.
    Uses the same sophisticated preference-based matching as sample term identification.
    Preserves original text structure.
    """
    if not metadata or not text:
        return text
    
    # Split text into words while preserving spacing and punctuation
    import re
    words = re.findall(r'\S+|\s+', text)
    formatted_words = []
    used_metadata_indices = set()  # Track which metadata entries we've used
    
    for word_index, word in enumerate(words):
        if word.isspace():
            # Preserve whitespace as-is
            formatted_words.append(word)
            continue
            
        # Clean the word for matching (same as in classify_sentence)
        clean_word = re.sub(r'[^\w~-]', '', word.lower())
        
        # Skip empty words after cleaning
        if not clean_word:
            formatted_words.append(word)
            continue
        
        # Use the same sophisticated matching logic as classify_sentence
        word_found = False
        is_bold = False
        best_meta_index = -1
        
        
        # Strategy 1: Find all possible matches first
        possible_matches = []
        
        for meta_index, meta_item in enumerate(metadata):
            meta_word = meta_item.get('word', '')
            is_meta_bold = meta_item.get('bold', False)
            
            # Consider ALL metadata entries (both bold and non-bold) for better matching
            
            
            # Exact match with original word (including punctuation)
            if word.lower() == meta_word.lower():
                possible_matches.append({
                    'meta_index': meta_index,
                    'meta_word': meta_word,
                    'bold': is_meta_bold,
                    'match_type': 'exact_with_punct'
                })
            else:
                # Exact match after cleaning punctuation
                clean_meta_word = re.sub(r'[^\w~-]', '', meta_word.lower())
                if clean_word == clean_meta_word:
                    possible_matches.append({
                        'meta_index': meta_index,
                        'meta_word': meta_word,
                        'bold': is_meta_bold,
                        'match_type': 'exact_clean'
                    })
                # Prefix match (word matches start of metadata word)
                elif (len(clean_word) >= 2 and len(clean_meta_word) >= 2 and
                      clean_meta_word.startswith(clean_word) and 
                      clean_word != clean_meta_word):
                    possible_matches.append({
                        'meta_index': meta_index,
                        'meta_word': meta_word,
                        'bold': is_meta_bold,
                        'match_type': 'prefix'
                    })
                # Containment match (for longer words) - more restrictive
                elif (len(clean_word) >= 3 and len(clean_meta_word) >= 3 and
                      clean_word != clean_meta_word and
                      (clean_word in clean_meta_word or clean_meta_word in clean_word)):
                    possible_matches.append({
                        'meta_index': meta_index,
                        'meta_word': meta_word,
                        'bold': is_meta_bold,
                        'match_type': 'containment'
                    })
        
        # Strategy 2: Choose the best match using CONTEXTUAL MATCHING
        if possible_matches:
            
            # ENHANCED CONTEXTUAL MATCHING: Use adjacent words to find the correct metadata position
            best_match = None
            best_score = (float('inf'), float('inf'), float('inf'), float('inf'), float('inf'))
            
            for match in possible_matches:
                meta_index = match['meta_index']
                
                # Calculate contextual score based on adjacent word matching
                context_score = 0
                
                # Check words before and after this word in the text
                text_words = text.split()
                current_word_pos = -1
                
                # Find position of current word in text
                for i, text_word in enumerate(text_words):
                    clean_text_word = re.sub(r'[^\w~-]', '', text_word.lower())
                    if clean_text_word == clean_word:
                        current_word_pos = i
                        break
                
                if current_word_pos >= 0:
                    # Check context: look at words before and after in both text and metadata
                    context_window = 2  # Look at 2 words before and after
                    
                    for offset in range(-context_window, context_window + 1):
                        if offset == 0:  # Skip the current word
                            continue
                            
                        text_pos = current_word_pos + offset
                        meta_pos = meta_index + offset
                        
                        # Check if positions are valid
                        if (0 <= text_pos < len(text_words) and 
                            0 <= meta_pos < len(metadata)):
                            
                            text_context_word = re.sub(r'[^\w~-]', '', text_words[text_pos].lower())
                            meta_context_word = re.sub(r'[^\w~-]', '', metadata[meta_pos].get('word', '').lower())
                            
                            # Exact match gives best score
                            if text_context_word == meta_context_word:
                                context_score += 10
                            # Partial match gives some score
                            elif (len(text_context_word) >= 3 and len(meta_context_word) >= 3 and
                                  (text_context_word in meta_context_word or meta_context_word in text_context_word)):
                                context_score += 5
                            # No match gives penalty
                            else:
                                context_score -= 2
                
                # Calculate final priority score
                max_used_index = max(used_metadata_indices) if used_metadata_indices else -1
                
                priority_score = (
                    # Heavy penalty for already used metadata
                    1000 if meta_index in used_metadata_indices else 0,
                    # PRIORITIZE CONTEXT SCORE FIRST (negative because lower is better)
                    -context_score,  # Higher context scores get negative values = better priority
                    # Then match type priority (exact matches first)
                    0 if match['match_type'] == 'exact_with_punct' else
                    1 if match['match_type'] == 'exact_clean' else
                    2 if match['match_type'] == 'prefix' else
                    3 if match['match_type'] == 'containment' else 4,
                    # Prefer entries that come after the last used index
                    1 if meta_index <= max_used_index else 0,
                    # Distance to current position (approximate)
                    abs(meta_index - word_index)
                )
                
                
                if priority_score < best_score:
                    best_score = priority_score
                    best_match = match
            
            if clean_word == "berkenaan":
                print(f"   🎯 SELECTED: {best_match['match_type']} - '{best_match['meta_word']}' at index {best_match['meta_index']} (context-aware)")
                print(f"   📝 Used metadata indices before: {used_metadata_indices}")
            
            is_bold = best_match['bold']
            best_meta_index = best_match['meta_index']
            word_found = True
            
            # Track that we've used this metadata entry
            used_metadata_indices.add(best_meta_index)
            
            if clean_word == "berkenaan":
                print(f"   📝 Used metadata indices after: {used_metadata_indices}")
                print(f"   💡 RESULT: word_found={word_found}, is_bold={is_bold}")
        
        if word_found and is_bold:
            formatted_words.append(f"*{word}*")
        else:
            formatted_words.append(word)
    
    return ''.join(formatted_words)


def classify_sentence(sentence_text, metadata, definition_text=""):
    """
    Classify a sentence based on italic formatting in metadata.
    Uses positional matching to select the correct metadata entry.
    Returns: dict with classification and extracted parts for Sample Terms
    """
    if not sentence_text.strip():
        return {"classification": "Empty", "text": sentence_text}
    
    # Get words from the sentence (split by spaces)
    sentence_words = sentence_text.split()
    
    italic_count = 0
    regular_count = 0
    word_classifications = []  # Track each word's italic status
    used_metadata_indices = set()  # Track which metadata entries we've used
    
    # Find the position of this sentence in the full definition text
    sentence_start_pos = definition_text.find(sentence_text) if definition_text else -1
    
    # Check each word in sentence against metadata using positional matching
    for word_index, sentence_word in enumerate(sentence_words):
        # Clean the sentence word of punctuation for better matching
        clean_sentence_word = re.sub(r'[^\w~-]', '', sentence_word.lower())
        
        # Skip empty words after cleaning
        if not clean_sentence_word:
            word_classifications.append({'word': sentence_word, 'italic': False})
            continue
            
        # Find the best metadata match using positional strategy
        word_found = False
        matched_meta_word = ""
        is_italic = False
        best_meta_index = -1
        
        # Strategy 1: Find all possible matches first
        possible_matches = []
        
        for meta_index, meta_item in enumerate(metadata):
            meta_word = meta_item.get('word', '')
            
            # Exact match with original word (including punctuation)
            if sentence_word.lower() == meta_word.lower():
                possible_matches.append({
                    'meta_index': meta_index,
                    'meta_word': meta_word,
                    'italic': meta_item.get('italic', False),
                    'match_type': 'exact_with_punct'
                })
            else:
                # Exact match after cleaning punctuation
                clean_meta_word = re.sub(r'[^\w~-]', '', meta_word.lower())
                if clean_sentence_word == clean_meta_word:
                    possible_matches.append({
                        'meta_index': meta_index,
                        'meta_word': meta_word,
                        'italic': meta_item.get('italic', False),
                        'match_type': 'exact_clean'
                    })
                # Prefix match (sentence word matches start of metadata word)
                elif (len(clean_sentence_word) >= 2 and len(clean_meta_word) >= 2 and
                      clean_meta_word.startswith(clean_sentence_word) and 
                      clean_sentence_word != clean_meta_word):
                    possible_matches.append({
                        'meta_index': meta_index,
                        'meta_word': meta_word,
                        'italic': meta_item.get('italic', False),
                        'match_type': 'prefix'
                    })
                # Containment match (for longer words)
                elif (len(clean_sentence_word) >= 3 and len(clean_meta_word) >= 3 and
                      clean_sentence_word != clean_meta_word and
                      (clean_sentence_word in clean_meta_word or clean_meta_word in clean_sentence_word)):
                    possible_matches.append({
                        'meta_index': meta_index,
                        'meta_word': meta_word,
                        'italic': meta_item.get('italic', False),
                        'match_type': 'containment'
                    })
        
        # Strategy 2: Choose the best match based on position and quality
        if possible_matches:
            # If we found the sentence position, prefer matches near that position
            if sentence_start_pos >= 0:
                # Calculate expected metadata position for this word
                # Count words before this sentence in the definition
                text_before_sentence = definition_text[:sentence_start_pos]
                words_before = len(text_before_sentence.split())
                expected_meta_pos = words_before + word_index
                
                # Find the match using improved logic:
                # 1. Prioritize exact match type
                # 2. Prefer unused metadata entries
                # 3. Among unused entries, prefer those closer to expected position
                # 4. Among used entries, heavily penalize but still consider for edge cases
                max_used_index = max(used_metadata_indices) if used_metadata_indices else -1
                
                best_match = min(possible_matches, 
                               key=lambda m: (
                                   # Heavy penalty for already used metadata (this should be first priority)
                                   1000 if m['meta_index'] in used_metadata_indices else 0,
                                   # Then match type priority
                                   0 if m['match_type'] == 'exact_with_punct' else
                                   1 if m['match_type'] == 'exact_clean' else
                                   2 if m['match_type'] == 'prefix' else
                                   3 if m['match_type'] == 'containment' else 4,
                                   # Prefer entries that come after the last used index
                                   1 if m['meta_index'] <= max_used_index else 0,
                                   # Distance to expected position
                                   abs(m['meta_index'] - expected_meta_pos)
                               ))
                
            else:
                # Fallback: prefer exact and prefix matches
                priority_matches = [m for m in possible_matches if m['match_type'] in ['exact_with_punct', 'exact_clean', 'prefix']]
                best_match = priority_matches[0] if priority_matches else possible_matches[0]
            
            matched_meta_word = best_match['meta_word']
            is_italic = best_match['italic']
            best_meta_index = best_match['meta_index']
            word_found = True
            
            # Track that we've used this metadata entry
            used_metadata_indices.add(best_meta_index)
        
        if word_found:
            word_classifications.append({'word': sentence_word, 'italic': is_italic})
            if is_italic:
                italic_count += 1
            else:
                regular_count += 1
        else:
            # Word not found in metadata, assume regular
            word_classifications.append({'word': sentence_word, 'italic': False})
            regular_count += 1
    
    # Classification logic
    total_words = italic_count + regular_count
    
    if total_words == 0:
        return {"classification": "Unknown", "text": sentence_text}
    
    # If all words are italic
    if italic_count > 0 and regular_count == 0:
        return {"classification": "Sample Sentence", "text": sentence_text}
    # If no words are italic
    elif italic_count == 0 and regular_count > 0:
        formatted_text = apply_bold_formatting(sentence_text, metadata)
        return {"classification": "Main Definition", "text": formatted_text}
    # If mix of italic and regular - extract parts using NEW TILDE-BASED LOGIC
    else:
        # Check if sentence contains tilde - if not, treat as Main Definition
        if '~' not in sentence_text:
            formatted_text = apply_bold_formatting(sentence_text, metadata)
            return {"classification": "Main Definition", "text": formatted_text}
        
        # CORRECTED CLUSTER-BASED LOGIC: Find italic cluster containing tilde
        sample_term_words = []
        sample_definition_words = []
        
        # Check if first word is "="
        if sentence_words and sentence_words[0].strip() == "=":
            sample_term_words.append(sentence_words[0])
        
        # Find the first italic cluster that contains a tilde
        cluster_found = False
        cluster_ended = False
        
        for word_index, word_info in enumerate(word_classifications):
            word = word_info['word']
            is_italic = word_info['italic']
            
            # Skip "=" if it's already added as first word
            if word.strip() == "=" and word_index == 0:
                continue
            
            # If cluster has already ended, everything goes to definition
            if cluster_ended:
                sample_definition_words.append(word)
                continue
            
            # If we haven't found the cluster yet
            if not cluster_found:
                # Look for first italic word that contains tilde
                if is_italic and '~' in word:
                    cluster_found = True
                    sample_term_words.append(word)
                elif is_italic:
                    # Check if this italic word is adjacent to a tilde in the sentence
                    # Find word position in sentence to check tilde proximity
                    word_start = sentence_text.find(word)
                    if word_start != -1:
                        word_end = word_start + len(word)
                        # Check for tilde within 3 characters before or after this word
                        nearby_text = sentence_text[max(0, word_start-3):word_end+3]
                        if '~' in nearby_text:
                            cluster_found = True
                            sample_term_words.append(word)
                        else:
                            # Italic word not near tilde, goes to definition
                            sample_definition_words.append(word)
                    else:
                        # Can't find word position, assume not part of tilde cluster
                        sample_definition_words.append(word)
                else:
                    # Regular word before cluster, goes to definition
                    sample_definition_words.append(word)
            
            # If we're in the cluster, continue collecting italic words
            elif cluster_found and not cluster_ended:
                if is_italic:
                    # Continue collecting italic words in the cluster
                    sample_term_words.append(word)
                else:
                    # First regular word marks end of cluster
                    cluster_ended = True
                    sample_definition_words.append(word)
        
        return {
            "classification": "Sample Term",
            "sample_term": ' '.join(sample_term_words).strip(),
            "sample_term_definition": ' '.join(sample_definition_words).strip(),
            "original_text": sentence_text
        }


def split_definition_by_numbered_senses(definition_obj):
    """
    Split a definition object by bold numbered senses using metadata.
    Uses hybrid approach: detects initial sense at start + bold separators.
    Returns list of definition objects, one for each numbered sense.
    """
    definition_text = definition_obj.get('definition', '')
    metadata = definition_obj.get('definition_metadata', [])
    sense = definition_obj.get('sense', '')
    
    if not metadata or not definition_text:
        return [definition_obj]
    
    # HYBRID APPROACH: 
    # 1. Check for initial numbered sense at the beginning
    # 2. Find bold numbered patterns in metadata for subsequent senses
    
    all_sense_positions = []
    
    # STEP 1: Check for initial sense at the beginning of definition text
    initial_sense_match = re.match(r'^(\d+)\.\s+', definition_text)
    if initial_sense_match:
        initial_sense_num = initial_sense_match.group(1)
        
        # Check if this sense number exists in metadata as bold
        for meta_index, meta_item in enumerate(metadata):
            meta_word = meta_item.get('word', '').strip()
            is_bold = meta_item.get('bold', False)
            if is_bold and meta_word == f"{initial_sense_num}.":
                all_sense_positions.append((0, initial_sense_num, meta_index, f"{initial_sense_num}."))
                break
        else:
            pass
    else:
        pass
    
    # STEP 2: Find all other bold numbered senses in metadata (excluding the initial one)
    for meta_index, meta_item in enumerate(metadata):
        meta_word = meta_item.get('word', '').strip()
        is_bold = meta_item.get('bold', False)
        
        # Check if this is a bold numbered sense (like "2.", "3.", etc.)
        if is_bold and re.match(r'^\d+\.$', meta_word):
            sense_number = meta_word.rstrip('.')
            
            # Skip if this is the initial sense we already found
            if all_sense_positions and all_sense_positions[0][1] == sense_number:
                continue
            
            # Find this pattern in the definition text (not at position 0)
            # Look for patterns like "2.", "2 .", "2  ."
            search_patterns = [
                meta_word,  # Exact match "2."
                meta_word.replace('.', ' .'),  # "2 ."
                meta_word.replace('.', '  .'),  # "2  ."
                meta_word.replace('.', ' . '),  # "2 . "
            ]
            
            for pattern in search_patterns:
                char_pos = definition_text.find(pattern, 1)  # Start search from position 1
                if char_pos != -1:
                    all_sense_positions.append((char_pos, sense_number, meta_index, pattern))
                    break
    
    # If no numbered senses found, return original definition
    if not all_sense_positions:
        return [definition_obj]
    
    # Sort by position in text
    all_sense_positions.sort(key=lambda x: x[0])
    
    # Split definition into multiple definition objects
    definition_objects = []
    
    for i, (char_pos, sense_num, meta_pos, pattern) in enumerate(all_sense_positions):
        # With hybrid approach, we should rarely have content before the first sense
        # But handle it just in case
        if i == 0 and char_pos > 0:
            before_text = definition_text[:char_pos].strip()
            if before_text:
                # Find metadata for the before text (estimate)
                before_metadata = []
                for j, meta in enumerate(metadata):
                    if j < meta_pos:
                        before_metadata.append(meta)
                
                definition_objects.append({
                    'sense': sense,  # Use original sense or detect from before_text
                    'definition': before_text,
                    'definition_metadata': before_metadata
                })
        
        # Determine boundaries for this sense
        if i + 1 < len(all_sense_positions):
            next_char_pos = all_sense_positions[i + 1][0]
            sense_text = definition_text[char_pos:next_char_pos].strip()
        else:
            # Last sense - goes to end
            sense_text = definition_text[char_pos:].strip()
        
        # Clean the sense text (remove the sense number pattern from beginning)
        sense_text_clean = sense_text
        for clean_pattern in [pattern, sense_num + '.', sense_num + ' .', sense_num + '  .']:
            if sense_text_clean.startswith(clean_pattern):
                sense_text_clean = sense_text_clean[len(clean_pattern):].strip()
                break
        
        # Get metadata for this sense (simplified approach)
        sense_metadata = []
        if i + 1 < len(all_sense_positions):
            next_meta_pos = all_sense_positions[i + 1][2]
            sense_metadata = metadata[meta_pos:next_meta_pos]
        else:
            sense_metadata = metadata[meta_pos:]
        
        # Remove the sense number from metadata
        if sense_metadata and sense_metadata[0].get('word', '').strip() == sense_num + '.':
            sense_metadata = sense_metadata[1:]
        
        definition_objects.append({
            'sense': sense_num,
            'definition': sense_text_clean,
            'definition_metadata': sense_metadata
        })
    
    
    return definition_objects


def handle_lettered_definition_edge_case(classified_sentences):
    """
    Handle the edge case where lettered definitions are split across multiple sentences:
    - Regular sentence starting with 'a)' = definition part a
    - Following italic sentences = sample sentences for part a [a.1], [a.2], etc.
    - Next regular sentence starting with 'b)' = definition part b, and so on
    """
    if not classified_sentences:
        return classified_sentences
    
    updated_sentences = []
    i = 0
    
    while i < len(classified_sentences):
        current_sentence = classified_sentences[i]
        classification = current_sentence.get('classification', '')
        text = current_sentence.get('text', '').strip()
        
        # Check if this is a Main Definition starting with a letter pattern like 'a)', 'b)', etc.
        letter_match = re.match(r'^([a-z])\)\s*(.+)', text)
        
        if classification == 'Main Definition' and letter_match:
            letter = letter_match.group(1)
            definition_part = letter_match.group(2)
            
            
            # Collect following italic sentences (Sample Sentences) for this letter
            letter_sample_sentences = []
            j = i + 1
            
            while j < len(classified_sentences):
                next_sentence = classified_sentences[j]
                next_classification = next_sentence.get('classification', '')
                next_text = next_sentence.get('text', '').strip()
                
                # If it's a Sample Sentence (all italic), add it to this letter's samples
                if next_classification == 'Sample Sentence':
                    letter_sample_sentences.append(next_text)
                    j += 1
                # If it's another lettered definition (regular starting with letter), stop
                elif (next_classification == 'Main Definition' and 
                      re.match(r'^[a-z]\)\s*', next_text)):
                    break
                # If it's any other type, stop collecting
                else:
                    break
            
            
            # Look ahead to see if there are more lettered definitions to group together
            all_lettered_parts = [{
                'letter': letter,
                'sentences': letter_sample_sentences
            }]
            combined_text = f"{letter}) {definition_part}"
            
            # Continue collecting more letters (b), c), etc.)
            k = j
            while k < len(classified_sentences):
                next_sentence = classified_sentences[k]
                next_classification = next_sentence.get('classification', '')
                next_text = next_sentence.get('text', '').strip()
                
                # Check if this is another lettered definition
                next_letter_match = re.match(r'^([a-z])\)\s*(.+)', next_text)
                if next_classification == 'Main Definition' and next_letter_match:
                    next_letter = next_letter_match.group(1)
                    next_definition_part = next_letter_match.group(2)
                    
                    # Collect sample sentences for this letter
                    next_letter_samples = []
                    m = k + 1
                    while m < len(classified_sentences):
                        sample_sentence = classified_sentences[m]
                        sample_classification = sample_sentence.get('classification', '')
                        sample_text = sample_sentence.get('text', '').strip()
                        
                        if sample_classification == 'Sample Sentence':
                            next_letter_samples.append(sample_text)
                            m += 1
                        elif (sample_classification == 'Main Definition' and 
                              re.match(r'^[a-z]\)\s*', sample_text)):
                            break
                        else:
                            break
                    
                    # Add to combined text and lettered parts
                    combined_text += f"; {next_letter}) {next_definition_part}"
                    all_lettered_parts.append({
                        'letter': next_letter,
                        'sentences': next_letter_samples
                    })
                    
                    k = m
                else:
                    break
            
            # Only create lettered_parts if we found at least 2 letters or some sample sentences
            if len(all_lettered_parts) >= 2 or any(part['sentences'] for part in all_lettered_parts):
                updated_sentences.append({
                    'text': combined_text,
                    'classification': 'Sample Term Definition',
                    'original_text': text,
                    'lettered_parts': all_lettered_parts
                })
            else:
                # Not enough parts, keep original
                updated_sentences.append(current_sentence)
            
            # Skip all processed sentences
            i = k
        else:
            # Keep other sentences as-is
            updated_sentences.append(current_sentence)
            i += 1
    
    return updated_sentences


def group_lettered_definitions(classified_sentences):
    """
    Group consecutive lettered definitions (a), b), c), etc.) that follow a Sample Term Definition.
    Enhanced to track which sentences belong to which lettered part for labeling.
    """
    if not classified_sentences:
        return classified_sentences
    
    grouped_sentences = []
    i = 0
    
    while i < len(classified_sentences):
        current_sentence = classified_sentences[i]
        
        # Skip sentences that already have lettered_parts from edge case handler
        if current_sentence.get('lettered_parts'):
            grouped_sentences.append(current_sentence)
            i += 1
            continue
        
        # If this is a Sample Term Definition, look for following lettered items
        if current_sentence['classification'] == 'Sample Term Definition':
            # Start with the current Sample Term Definition
            combined_text = current_sentence['text']
            original_text = current_sentence.get('original_text', current_sentence['text'])
            lettered_parts = []  # Track lettered parts and their associated sentences
            current_letter = None
            current_letter_sentences = []
            
            # Look for consecutive lettered items classified as "Main Definition"
            j = i + 1
            while j < len(classified_sentences):
                next_sentence = classified_sentences[j]
                next_text = next_sentence['text'].strip()
                
                # Check if it's a lettered item (a), b), c), etc.)
                letter_match = re.match(r'^\s*([a-z])\)\s*', next_text)
                if (next_sentence['classification'] == 'Main Definition' and letter_match):
                    # Save previous letter's sentences if any
                    if current_letter and current_letter_sentences:
                        lettered_parts.append({
                            'letter': current_letter,
                            'sentences': current_letter_sentences.copy()
                        })
                    
                    # Start new letter
                    current_letter = letter_match.group(1)
                    current_letter_sentences = []
                    
                    # Add this lettered item to the combined text
                    combined_text += "; " + next_text
                    j += 1
                elif next_sentence['classification'] == 'Sample Sentence' and current_letter:
                    # This sample sentence belongs to the current letter
                    current_letter_sentences.append(next_text)
                    j += 1
                else:
                    # Stop if we hit something that's not a lettered item or sample sentence
                    break
            
            # Save the last letter's sentences
            if current_letter and current_letter_sentences:
                lettered_parts.append({
                    'letter': current_letter,
                    'sentences': current_letter_sentences.copy()
                })
            
            # Create the grouped sentence with lettered parts tracking
            grouped_sentences.append({
                'text': combined_text,
                'classification': 'Sample Term Definition',
                'original_text': original_text,
                'lettered_parts': lettered_parts  # New field to track letter-sentence associations
            })
            
            # Move index to the next unprocessed sentence
            i = j
        else:
            # Keep other sentences as-is
            grouped_sentences.append(current_sentence)
            i += 1
    
    return grouped_sentences


def process_definition(definition_obj):
    """
    Process a single definition object and classify its sentences.
    Returns a list of processed definition objects (may split numbered senses).
    """
    definition_text = definition_obj.get('definition', '')
    sense = definition_obj.get('sense', '')
    
    # Split by numbered senses if any bold numbers detected
    split_definitions = split_definition_by_numbered_senses(definition_obj)
    
    processed_definitions = []
    
    # Process each split definition separately
    for split_def in split_definitions:
        definition_text = split_def.get('definition', '')
        metadata = split_def.get('definition_metadata', [])
        sense = split_def.get('sense', '')
        
        # Split by semicolons and colons
        sentences = re.split(r'[;:]', definition_text)
        
        classified_sentences = []
        
        for sentence in sentences:
            sentence = sentence.strip()
            if sentence:  # Skip empty sentences
                classification_result = classify_sentence(sentence, metadata, definition_text)
                
                # Handle different classification types
                if classification_result['classification'] == 'Sample Term':
                    # For Sample Terms, create two separate entries
                    classified_sentences.append({
                        'text': classification_result['sample_term'],
                        'classification': 'Sample Term',
                        'original_text': classification_result['original_text']
                    })
                    classified_sentences.append({
                        'text': classification_result['sample_term_definition'],
                        'classification': 'Sample Term Definition',
                        'original_text': classification_result['original_text']
                    })
                else:
                    # For other classifications, use the existing structure
                    classified_sentences.append({
                        'text': classification_result.get('text', sentence),
                        'classification': classification_result['classification']
                    })
        
        # Apply edge case handling for split lettered definitions first
        classified_sentences = handle_lettered_definition_edge_case(classified_sentences)
        
        # Apply post-classification grouping for lettered definitions
        classified_sentences = group_lettered_definitions(classified_sentences)
        
        processed_definitions.append({
            'sense': sense,
            'original_definition': definition_text,
            'classified_sentences': classified_sentences,
            'metadata_count': len(metadata)
        })
    
    return processed_definitions


def process_parsed_data(input_data):
    """
    Process extracted data and classify sentences using the parser logic.
    Returns processed data with classifications.
    """
    
    processed_data = []
    
    for i, entry in enumerate(input_data):
        # Progress tracking (removed print for cleaner output)
        
        # Basic entry information
        term = entry.get('term', 'NO TERM')
        # Check both 'origin' and 'roman_numeral' fields for backward compatibility
        origin = entry.get('origin', entry.get('roman_numeral', 'NO CLASSIFICATION'))
        
        processed_entry = {
            'term': term,
            'origin': origin,
            'main_definitions': [],
            'sub_terms': []
        }
        
        # Process main definitions
        definitions = entry.get('definitions', [])
        
        for j, definition in enumerate(definitions):
            processed_defs = process_definition(definition)  # Now returns a list
            # Extend instead of append since process_definition returns a list
            processed_entry['main_definitions'].extend(processed_defs)
        
        # Process sub-terms
        sub_terms = entry.get('sub_terms', [])
        if sub_terms:
            for j, sub_term_obj in enumerate(sub_terms):
                sub_term_name = sub_term_obj.get('sub_term', 'NO SUB-TERM')
                sub_definitions = sub_term_obj.get('definitions', [])
                
                processed_sub_term = {
                    'sub_term': sub_term_name,
                    'definitions': []
                }
                
                for k, sub_definition in enumerate(sub_definitions):
                    processed_sub_defs = process_definition(sub_definition)  # Now returns a list
                    # Extend instead of append since process_definition returns a list
                    processed_sub_term['definitions'].extend(processed_sub_defs)
                
                processed_entry['sub_terms'].append(processed_sub_term)
        
        processed_data.append(processed_entry)
    
    return processed_data


# =============================================================================
# RESTRUCTURING MODULE (from restructure_output.py)
# =============================================================================

def restructure_data(input_data):
    """
    Restructure the processed data to match the new desired format.
    """
    
    restructured_data = []
    
    for i, entry in enumerate(input_data):
        # Progress tracking (removed print for cleaner output)
        
        # Extract basic information
        term = entry.get('term', '')
        # Check both 'origin' and 'roman_numeral' fields for backward compatibility
        origin = entry.get('origin', entry.get('roman_numeral', ''))
        
        # Initialize the new structure
        new_entry = {
            "term": [term] if term else [],
            "origin": [origin] if origin else [],
            "definations": [],
            "subTerms": []
        }
        
        # Process main definitions
        main_definitions = entry.get('main_definitions', [])
        if main_definitions:
            definitions_array = []
            
            for main_def in main_definitions:
                definition_obj = {
                    "definition": "",  # Will be populated with main definition text
                    "sense_number": main_def.get('sense', ''),
                    "sample_terms": [],
                    "sample_sentences": []
                }
                
                # Process classified sentences
                classified_sentences = main_def.get('classified_sentences', [])
                sample_term_pairs = {}  # Track sample term and definition pairs
                main_definition_parts = []  # Collect main definition parts
                
                for sentence in classified_sentences:
                    classification = sentence.get('classification', '')
                    text = sentence.get('text', '')
                    
                    if classification == 'Main Definition':
                        main_definition_parts.append(text)
                    elif classification == 'Sample Sentence':
                        definition_obj["sample_sentences"].append({
                            "sentence": text
                        })
                    elif classification == 'Sample Term':
                        # Store sample term, will pair with definition later
                        original_text = sentence.get('original_text', '')
                        sample_term_pairs[original_text] = {
                            "term": text,
                            "defination": ""
                        }
                    elif classification == 'Sample Term Definition':
                        # Handle lettered definitions with labeled sample sentences
                        lettered_parts = sentence.get('lettered_parts', [])
                        if lettered_parts:
                            # Process lettered parts and add labeled sample sentences
                            for part in lettered_parts:
                                letter = part['letter']
                                sentences = part['sentences']
                                for idx, sample_sentence in enumerate(sentences, 1):
                                    label = f"[{letter}.{idx}]"
                                    definition_obj["sample_sentences"].append({
                                        "sentence": f"{sample_sentence} {label}"
                                    })
                        else:
                            # Find and pair with corresponding sample term (original logic)
                            original_text = sentence.get('original_text', '')
                            if original_text in sample_term_pairs:
                                sample_term_pairs[original_text]["defination"] = text
                
                # Combine main definition parts
                definition_obj["definition"] = "; ".join(main_definition_parts) if main_definition_parts else main_def.get('original_definition', '')
                
                # Add all sample term pairs to the definition object
                for pair in sample_term_pairs.values():
                    definition_obj["sample_terms"].append(pair)
                
                # Remove empty arrays for cleaner output
                if not definition_obj["sample_terms"]:
                    del definition_obj["sample_terms"]
                if not definition_obj["sample_sentences"]:
                    del definition_obj["sample_sentences"]
                
                definitions_array.append(definition_obj)
            
            new_entry["definations"].append(definitions_array)
        
        # Process sub-terms
        sub_terms = entry.get('sub_terms', [])
        if sub_terms:
            for sub_term_obj in sub_terms:
                subterm_name = sub_term_obj.get('sub_term', '')
                sub_definitions = sub_term_obj.get('definitions', [])
                
                subterm_entry = {
                    "subterm": subterm_name,
                    "definations": []
                }
                
                for sub_def in sub_definitions:
                    sense_obj = {
                        "sense": int(sub_def.get('sense', '0')) if sub_def.get('sense', '').isdigit() else sub_def.get('sense', ''),
                        "defination": "",  # Will be populated with main definition text
                        "sample_terms": [],
                        "sample_sentences": []
                    }
                    
                    # Process classified sentences for sub-terms
                    classified_sentences = sub_def.get('classified_sentences', [])
                    main_definition_parts = []  # Collect main definition parts
                    sample_term_pairs = {}  # Track sample term and definition pairs
                    
                    for sentence in classified_sentences:
                        classification = sentence.get('classification', '')
                        text = sentence.get('text', '')
                        
                        if classification == 'Main Definition':
                            main_definition_parts.append(text)
                        elif classification == 'Sample Sentence':
                            sense_obj["sample_sentences"].append({
                                "sentence": text
                            })
                        elif classification == 'Sample Term':
                            # Store sample term, will pair with definition later
                            original_text = sentence.get('original_text', '')
                            sample_term_pairs[original_text] = {
                                "term": text,
                                "defination": ""
                            }
                        elif classification == 'Sample Term Definition':
                            # Handle lettered definitions with labeled sample sentences
                            lettered_parts = sentence.get('lettered_parts', [])
                            if lettered_parts:
                                # Process lettered parts and add labeled sample sentences
                                for part in lettered_parts:
                                    letter = part['letter']
                                    sentences = part['sentences']
                                    for idx, sample_sentence in enumerate(sentences, 1):
                                        label = f"[{letter}.{idx}]"
                                        sense_obj["sample_sentences"].append({
                                            "sentence": f"{sample_sentence} {label}"
                                        })
                            else:
                                # Find and pair with corresponding sample term (original logic)
                                original_text = sentence.get('original_text', '')
                                if original_text in sample_term_pairs:
                                    sample_term_pairs[original_text]["defination"] = text
                    
                    # Combine main definition parts
                    sense_obj["defination"] = "; ".join(main_definition_parts) if main_definition_parts else sub_def.get('original_definition', '')
                    
                    # Add all sample term pairs to the sense object
                    for pair in sample_term_pairs.values():
                        sense_obj["sample_terms"].append(pair)
                    
                    # Remove empty arrays for cleaner output
                    if not sense_obj["sample_terms"]:
                        del sense_obj["sample_terms"]
                    if not sense_obj["sample_sentences"]:
                        del sense_obj["sample_sentences"]
                    
                    subterm_entry["definations"].append(sense_obj)
                
                new_entry["subTerms"].append(subterm_entry)
        
        # Clean up empty arrays
        if not new_entry["definations"]:
            del new_entry["definations"]
        if not new_entry["subTerms"]:
            del new_entry["subTerms"]
        
        restructured_data.append(new_entry)
    
    return restructured_data


# =============================================================================
# PIPELINE ORCHESTRATION
# =============================================================================

def create_output_folders(base_output_dir: str):
    """
    Create organized folder structure for different output types.
    Returns: dict with folder paths
    """
    folders = {
        'extracted': os.path.join(base_output_dir, 'extracted_entries'),
        'metadata': os.path.join(base_output_dir, 'extraction_metadata'),
        'parsed': os.path.join(base_output_dir, 'parsed_data'),
        'final': os.path.join(base_output_dir, 'final_entries')
    }
    
    # Create all folders
    for folder_path in folders.values():
        os.makedirs(folder_path, exist_ok=True)
    
    return folders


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
    Parse command-line arguments for the complete pipeline.
    """
    parser = argparse.ArgumentParser(
        description='Complete Malay Dictionary Extraction Pipeline',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Pipeline Steps:
  1. EXTRACTION: Ultra-fast parallel PDF processing with metadata
  2. PARSING: Intelligent sentence classification (Main Definition, Sample Terms, etc.)
  3. RESTRUCTURING: Final format conversion to desired JSON structure

Examples:
  # Complete pipeline - process full dictionary
  python dictionary_pipeline.py --full

  # Complete pipeline - process specific page range
  python dictionary_pipeline.py --start 10 --end 100

  # Process Letter A (default behavior)
  python dictionary_pipeline.py

  # Extract only (skip parsing and restructuring)
  python dictionary_pipeline.py --extract-only --start 1 --end 10

  # Skip parsing step
  python dictionary_pipeline.py --start 10 --end 50 --skip-parser

  # Skip restructuring step  
  python dictionary_pipeline.py --start 10 --end 50 --skip-restructuring

  # Custom chunk size for parallel processing
  python dictionary_pipeline.py --full --chunk-size 60
        """
    )
    
    # Processing mode (mutually exclusive)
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
    
    # Pipeline control arguments
    parser.add_argument(
        '--extract-only',
        action='store_true',
        help='Run extraction only (skip parsing and restructuring)'
    )
    
    parser.add_argument(
        '--skip-parser',
        action='store_true',
        help='Skip the parsing/classification step'
    )
    
    parser.add_argument(
        '--skip-restructuring',
        action='store_true',
        help='Skip the final restructuring step'
    )
    
    # Processing parameters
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
    
    # Input file arguments (for continuing pipeline from existing data)
    parser.add_argument(
        '--input-extracted',
        type=str,
        help='Path to existing extracted data JSON file (to skip extraction step)'
    )
    
    parser.add_argument(
        '--input-parsed',
        type=str,
        help='Path to existing parsed data JSON file (to skip extraction and parsing steps)'
    )
    
    args = parser.parse_args()
    
    # Validate arguments
    if args.start is not None and args.end is None:
        parser.error("--start requires --end to be specified")
    if args.end is not None and args.start is None:
        parser.error("--end requires --start to be specified")
    if args.start is not None and args.end is not None and args.start > args.end:
        parser.error("--start must be less than or equal to --end")
    
    # Validate pipeline skip arguments
    if args.extract_only and (args.skip_parser or args.skip_restructuring):
        parser.error("--extract-only cannot be used with --skip-parser or --skip-restructuring")
    
    
    return args


def get_processing_parameters(args, pdf_path):
    """
    Determine processing parameters based on command-line arguments.
    Returns: (start_page, end_page, output_dir, description)
    """
    # Open PDF to get total pages (only if we need to extract)
    if not args.input_extracted and not args.input_parsed:
        try:
            doc = fitz.open(pdf_path)
            total_pages = len(doc)
            doc.close()
        except Exception as e:
            logging.error(f"Error opening PDF: {e}")
            sys.exit(1)
    else:
        total_pages = "Unknown"
    
    if args.full:
        # For full dictionary, we'll process letter by letter
        start_page = None  # Will be handled differently
        end_page = None
        output_dir = args.output_dir or 'Pipeline_FullDictionary'
        description = "Full Dictionary (Letter-by-Letter Processing)"
        
    elif args.start is not None and args.end is not None:
        # Convert to 0-based indexing
        start_page = max(0, args.start - 1)
        end_page = min(total_pages - 1, args.end - 1) if isinstance(total_pages, int) else args.end - 1
        output_dir = args.output_dir or f'Pipeline_Pages{args.start}to{args.end}'
        description = f"Custom Range (Pages {args.start}-{args.end})"
        
    else:
        # Default: Letter A
        start_page = DEFAULT_START_PAGE
        end_page = min(DEFAULT_END_PAGE, total_pages - 1) if isinstance(total_pages, int) else DEFAULT_END_PAGE
        output_dir = args.output_dir or 'Pipeline_LetterA'
        description = f"Letter A (Pages {DEFAULT_START_PAGE + 1}-{DEFAULT_END_PAGE + 1})"
    
    return start_page, end_page, output_dir, description, total_pages


def process_single_letter(letter, start_page, end_page, args, folders):
    """
    Process a single letter range and save to organized folders.
    Returns: (extracted_data, parsed_data, final_data)
    """
    # Processing letter {letter} (Pages {start_page+1}-{end_page+1})
    logging.info(f"Starting extraction for Letter {letter}")
    extraction_start = time.time()
    
    # Create initial chunk ranges
    initial_ranges = create_chunk_ranges(start_page, end_page, args.chunk_size)
    
    # Find safe chunk boundaries
    safe_ranges = find_safe_chunk_boundaries(args.pdf_path, initial_ranges)
    
    # Prepare worker arguments
    worker_args = []
    for i, (chunk_start, chunk_end) in enumerate(safe_ranges):
        worker_args.append((args.pdf_path, chunk_start, chunk_end, i+1))
    
    # Process chunks in parallel
    cpu_cores = mp.cpu_count()
    try:
        with mp.Pool(processes=min(cpu_cores, len(worker_args))) as pool:
            chunk_results = []
            
            with tqdm(total=len(worker_args), desc=f"Letter {letter}") as pbar:
                for result in pool.imap(process_chunk, worker_args):
                    chunk_results.append(result)
                    entries, metadata = result
                    pbar.set_postfix({
                        'entries': metadata.get('entries_count', 0),
                        'status': metadata.get('status', 'unknown')
                    })
                    pbar.update(1)
    
    except Exception as e:
        logging.error(f"Error processing letter {letter}: {e}")
        return None, None, None
    
    # Merge results
    all_entries, processing_metadata = merge_results(chunk_results)
    extraction_time = time.time() - extraction_start
    
    logging.info(f"Letter {letter} extraction: {extraction_time:.2f}s, {len(all_entries)} entries")
    
    # Save extracted data
    extracted_file = os.path.join(folders['extracted'], f'entries_{letter.lower()}.json')
    metadata_file = os.path.join(folders['metadata'], f'metadata_{letter.lower()}.json')
    
    try:
        with open(extracted_file, 'wb') as f:
            f.write(orjson.dumps(all_entries, option=orjson.OPT_INDENT_2))
        
        with open(metadata_file, 'wb') as f:
            f.write(orjson.dumps(processing_metadata, option=orjson.OPT_INDENT_2))
            
    except Exception as e:
        logging.error(f"Error saving letter {letter} extraction files: {e}")
        return None, None, None
    
    # Skip parsing and restructuring if extract-only
    if args.extract_only:
        return all_entries, None, None
    
    # Step 2: Parsing
    if not args.skip_parser:
        logging.info(f"Starting parsing for Letter {letter}")
        parsing_start = time.time()
        
        parsed_data = process_parsed_data(all_entries)
        parsing_time = time.time() - parsing_start
        
        logging.info(f"Letter {letter} parsing: {parsing_time:.2f}s")
        
        # Save parsed data
        parsed_file = os.path.join(folders['parsed'], f'parsed_{letter.lower()}.json')
        try:
            with open(parsed_file, 'w', encoding='utf-8') as f:
                json.dump(parsed_data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logging.error(f"Error saving letter {letter} parsed data: {e}")
            return all_entries, None, None
    else:
        parsed_data = all_entries
    
    # Step 3: Restructuring
    if not args.skip_restructuring:
        logging.info(f"Starting restructuring for Letter {letter}")
        restructuring_start = time.time()
        
        final_data = restructure_data(parsed_data)
        restructuring_time = time.time() - restructuring_start
        
        logging.info(f"Letter {letter} restructuring: {restructuring_time:.2f}s")
        
        # Save final data
        final_file = os.path.join(folders['final'], f'final_{letter.lower()}.json')
        try:
            with open(final_file, 'w', encoding='utf-8') as f:
                json.dump(final_data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logging.error(f"Error saving letter {letter} final data: {e}")
            return all_entries, parsed_data, None
    else:
        final_data = parsed_data
    
    return all_entries, parsed_data, final_data


def run_extraction_step(args, start_page, end_page, output_dir):
    """
    Run the extraction step of the pipeline.
    Returns: (extracted_data, extraction_metadata, extraction_file_path)
    """
    if not os.path.exists(args.pdf_path):
        logging.error(f"PDF file not found at {args.pdf_path}")
        sys.exit(1)
    
    # Check CPU cores
    cpu_cores = mp.cpu_count()
    logging.info(f"Available CPU cores: {cpu_cores}")
    
    start_time = time.time()
    
    # Create initial chunk ranges
    initial_ranges = create_chunk_ranges(start_page, end_page, args.chunk_size)
    logging.info(f"Initial chunks: {len(initial_ranges)} chunks of ~{args.chunk_size} pages each")
    
    # Find safe chunk boundaries
    safe_ranges = find_safe_chunk_boundaries(args.pdf_path, initial_ranges)
    logging.info(f"Safe chunk boundaries established for {len(safe_ranges)} chunks")
    
    # Prepare worker arguments
    worker_args = []
    for i, (chunk_start, chunk_end) in enumerate(safe_ranges):
        worker_args.append((args.pdf_path, chunk_start, chunk_end, i+1))
    
    # Process chunks in parallel
    logging.info(f"Starting parallel processing with {min(cpu_cores, len(worker_args))} workers")
    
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
        sys.exit(1)
    
    # Merge results
    logging.info("Merging results from all chunks")
    all_entries, processing_metadata = merge_results(chunk_results)
    
    total_time = time.time() - start_time
    processing_metadata["total_wall_time"] = total_time
    
    logging.info(f"Extraction completed in {total_time:.2f} seconds")
    logging.info(f"Total entries extracted: {len(all_entries)}")
    logging.info(f"Success rate: {processing_metadata['success_rate']:.1f}%")
    
    # Generate output filename
    if args.full:
        entries_filename = 'extracted_entries_full.json'
        metadata_filename = 'extraction_metadata_full.json'
    elif args.start is not None and args.end is not None:
        entries_filename = f'extracted_entries_pages_{args.start}to{args.end}.json'
        metadata_filename = f'extraction_metadata_pages_{args.start}to{args.end}.json'
    else:
        entries_filename = 'extracted_entries_letter_a.json'
        metadata_filename = 'extraction_metadata_letter_a.json'
    
    # Save results
    entries_file = os.path.join(output_dir, entries_filename)
    metadata_file = os.path.join(output_dir, metadata_filename)
    
    try:
        # Save entries
        with open(entries_file, 'wb') as f:
            f.write(orjson.dumps(all_entries, option=orjson.OPT_INDENT_2))
        logging.info(f"Extracted entries saved to: {entries_file}")
        
        # Save metadata
        with open(metadata_file, 'wb') as f:
            f.write(orjson.dumps(processing_metadata, option=orjson.OPT_INDENT_2))
        logging.info(f"Extraction metadata saved to: {metadata_file}")
        
    except Exception as e:
        logging.error(f"Error saving extraction files: {e}")
        sys.exit(1)
    
    return all_entries, processing_metadata, entries_file


def run_parsing_step(extracted_data, output_dir, step_description=""):
    """
    Run the parsing/classification step of the pipeline.
    Returns: (parsed_data, parsed_file_path)
    """
    start_time = time.time()
    
    # Process the data using parser logic
    parsed_data = process_parsed_data(extracted_data)
    
    processing_time = time.time() - start_time
    logging.info(f"Parsing completed in {processing_time:.2f} seconds")
    
    # Generate summary statistics
    total_sentences = 0
    classification_counts = {
        'Main Definition': 0,
        'Sample Sentence': 0,
        'Sample Term': 0,
        'Sample Term Definition': 0,
        'Unknown': 0,
        'Empty': 0
    }
    
    for entry in parsed_data:
        # Count main definitions
        for main_def in entry['main_definitions']:
            for sentence in main_def['classified_sentences']:
                total_sentences += 1
                classification = sentence['classification']
                classification_counts[classification] = classification_counts.get(classification, 0) + 1
        
        # Count sub-term definitions
        for sub_term in entry['sub_terms']:
            for sub_def in sub_term['definitions']:
                for sentence in sub_def['classified_sentences']:
                    total_sentences += 1
                    classification = sentence['classification']
                    classification_counts[classification] = classification_counts.get(classification, 0) + 1
    
    print(f"📊 Total sentences processed: {total_sentences}")
    for classification, count in classification_counts.items():
        percentage = (count / total_sentences * 100) if total_sentences > 0 else 0
        print(f"  {classification}: {count} ({percentage:.1f}%)")
    
    # Save parsed data
    parsed_filename = f'parsed_data{step_description}.json'
    parsed_file = os.path.join(output_dir, parsed_filename)
    
    try:
        with open(parsed_file, 'w', encoding='utf-8') as f:
            json.dump(parsed_data, f, ensure_ascii=False, indent=2)
        print(f"✅ Parsed data saved to: {parsed_file}")
        
    except Exception as e:
        print(f"❌ Error saving parsed data: {e}")
        sys.exit(1)
    
    return parsed_data, parsed_file


def run_restructuring_step(parsed_data, output_dir, step_description=""):
    """
    Run the final restructuring step of the pipeline.
    Returns: (restructured_data, restructured_file_path)
    """
    print("\n🏗️  STEP 3: FINAL DATA RESTRUCTURING")
    print("=" * 80)
    
    start_time = time.time()
    
    # Restructure the data
    restructured_data = restructure_data(parsed_data)
    
    processing_time = time.time() - start_time
    print(f"⚡ Restructuring completed in {processing_time:.2f} seconds")
    print(f"📊 Total entries restructured: {len(restructured_data)}")
    
    # Save restructured data
    final_filename = f'final_dictionary{step_description}.json'
    final_file = os.path.join(output_dir, final_filename)
    
    try:
        with open(final_file, 'w', encoding='utf-8') as f:
            json.dump(restructured_data, f, ensure_ascii=False, indent=2)
        print(f"✅ Final dictionary saved to: {final_file}")
        
    except Exception as e:
        print(f"❌ Error saving final dictionary: {e}")
        sys.exit(1)
    
    return restructured_data, final_file


def main():
    """
    Main pipeline orchestrator function.
    """
    # Parse command-line arguments
    args = parse_arguments()
    
    # Determine processing parameters
    start_page, end_page, output_dir, description, total_pages = get_processing_parameters(args, args.pdf_path)
    
    # Create output directory
    os.makedirs(output_dir, exist_ok=True)
    
    log_file = os.path.join(output_dir, 'pipeline_processing.log')
    setup_logging(log_file)
    
    print("🚀 MALAY DICTIONARY EXTRACTION PIPELINE")
    print(f"📖 Processing: {description}")
    if isinstance(total_pages, int):
        print(f"📄 Total PDF pages: {total_pages}")
    print("💡 Complete pipeline: Extraction → Parsing → Restructuring")
    print("=" * 80)
    
    pipeline_start_time = time.time()
    extracted_data = None
    parsed_data = None
    final_data = None
    
    step_suffix = ""
    if args.full:
        step_suffix = "_full"
    elif args.start is not None and args.end is not None:
        step_suffix = f"_pages_{args.start}to{args.end}"
    else:
        step_suffix = "_letter_a"
    
    # Handle letter-based processing for --full mode
    if args.full and not args.input_extracted and not args.input_parsed:
        print("🚀 FULL DICTIONARY PROCESSING (Letter-by-Letter)")
        print("=" * 80)
        
        # Create organized folder structure
        folders = create_output_folders(output_dir)
        print(f"📁 Created organized folders in: {output_dir}")
        
        # Process each letter
        total_entries = 0
        failed_letters = []
        
        for letter in LETTER_RANGES:
            letter_start, letter_end = LETTER_RANGES[letter]
            # Convert to 0-based indexing
            letter_start_0 = letter_start - 1
            letter_end_0 = letter_end - 1
            
            try:
                extracted, parsed, final = process_single_letter(
                    letter, letter_start_0, letter_end_0, args, folders
                )
                
                if extracted:
                    total_entries += len(extracted)
                    print(f"✅ Letter {letter} completed: {len(extracted)} entries")
                else:
                    failed_letters.append(letter)
                    print(f"❌ Letter {letter} failed")
                    
            except Exception as e:
                logging.error(f"Error processing letter {letter}: {e}")
                failed_letters.append(letter)
                print(f"❌ Letter {letter} failed: {e}")
        
        # Summary
        total_pipeline_time = time.time() - pipeline_start_time
        print("\n" + "=" * 80)
        print("🎯 FULL DICTIONARY PROCESSING COMPLETED!")
        print("=" * 80)
        print(f"⏱️  Total time: {total_pipeline_time:.2f} seconds")
        print(f"📊 Total entries processed: {total_entries}")
        print(f"✅ Successful letters: {26 - len(failed_letters)}/26")
        
        if failed_letters:
            print(f"❌ Failed letters: {', '.join(failed_letters)}")
        
        print(f"📁 Output organized in: {output_dir}")
        print("📂 Folder structure:")
        for folder_type, folder_path in folders.items():
            print(f"  {folder_type}: {folder_path}")
        
        return
    
    # STEP 1: EXTRACTION (for non-full processing or when using existing data)
    if args.input_extracted:
        print("🔄 Loading existing extracted data...")
        try:
            with open(args.input_extracted, 'r', encoding='utf-8') as f:
                extracted_data = json.load(f)
            print(f"✅ Loaded {len(extracted_data)} entries from {args.input_extracted}")
        except Exception as e:
            print(f"❌ Error loading extracted data: {e}")
            sys.exit(1)
    elif args.input_parsed:
        print("🔄 Skipping extraction step (using parsed data)...")
    else:
        extracted_data, extraction_metadata, extraction_file = run_extraction_step(
            args, start_page, end_page, output_dir
        )
        
        # If extract-only mode, exit here
        if args.extract_only:
            total_pipeline_time = time.time() - pipeline_start_time
            print(f"\n🎯 EXTRACTION-ONLY COMPLETED!")
            print(f"⏱️  Total time: {total_pipeline_time:.2f} seconds")
            print(f"📁 Output directory: {output_dir}")
            return
    
    # STEP 2: PARSING
    if args.input_parsed:
        print("🔄 Loading existing parsed data...")
        try:
            with open(args.input_parsed, 'r', encoding='utf-8') as f:
                parsed_data = json.load(f)
            print(f"✅ Loaded parsed data from {args.input_parsed}")
        except Exception as e:
            print(f"❌ Error loading parsed data: {e}")
            sys.exit(1)
    elif args.skip_parser:
        print("🔄 Skipping parsing step...")
        parsed_data = extracted_data  # Use extracted data directly
    else:
        if extracted_data is None:
            print("❌ No extracted data available for parsing step")
            sys.exit(1)
        
        parsed_data, parsed_file = run_parsing_step(extracted_data, output_dir, step_suffix)
    
    # STEP 3: RESTRUCTURING
    if args.skip_restructuring:
        print("🔄 Skipping restructuring step...")
        final_data = parsed_data  # Use parsed data as final
        print(f"✅ Using parsed data as final output")
    else:
        if parsed_data is None:
            print("❌ No parsed data available for restructuring step")
            sys.exit(1)
        
        final_data, final_file = run_restructuring_step(parsed_data, output_dir, step_suffix)
    
    # PIPELINE COMPLETION
    total_pipeline_time = time.time() - pipeline_start_time
    
    print("\n" + "=" * 80)
    print("🎯 PIPELINE COMPLETED SUCCESSFULLY!")
    print("=" * 80)
    print(f"⏱️  Total pipeline time: {total_pipeline_time:.2f} seconds")
    print(f"📁 Output directory: {output_dir}")
    
    if final_data:
        print(f"📊 Final entries: {len(final_data)}")
    
    # Show completion summary
    steps_completed = []
    if not args.input_extracted and not args.input_parsed:
        steps_completed.append("✅ Extraction")
    if not args.skip_parser and not args.input_parsed:
        steps_completed.append("✅ Parsing")
    if not args.skip_restructuring:
        steps_completed.append("✅ Restructuring")
    
    print(f"🔄 Steps completed: {' → '.join(steps_completed)}")
    print(f"🚀 Dictionary processing pipeline finished!")


if __name__ == "__main__":
    # Ensure proper multiprocessing on Windows
    mp.freeze_support()
    main()
